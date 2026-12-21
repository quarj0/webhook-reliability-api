package main

import (
	"bytes"
	"context"
	"errors"
	"sort"

	"github.com/jackc/pgx/v5"
)

func (s postgresStore) acceptInbound(ctx context.Context, source inboundSource, msg inboundMessage) (inboundResult, error) {
	results, err := s.acceptInboundBatch(ctx, source, []inboundMessage{msg})
	if err != nil {
		return inboundResult{}, err
	}
	return results[0], nil
}

func (s postgresStore) acceptInboundBatch(ctx context.Context, source inboundSource, messages []inboundMessage) ([]inboundResult, error) {
	if len(messages) == 0 || len(messages) > inboundBatchLimit(source.Provider) {
		return nil, errors.New("invalid inbound batch size")
	}
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	var limit *int64
	var pollingCommissioned bool
	err = tx.QueryRow(ctx, `SELECT monthly_limit,(environment='production' AND polling_admission_epoch IS NOT NULL) FROM hookstride_data.projects WHERE id=$1 AND active AND ((NOT $2 AND config_expires_at IS NULL) OR config_expires_at>transaction_timestamp()) FOR SHARE`, source.Project, source.snapshot != nil).Scan(&limit, &pollingCommissioned)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errDestination
	}
	if err != nil {
		return nil, err
	}
	if source.snapshot != nil {
		var current bool
		err := tx.QueryRow(ctx, `
			SELECT true FROM hookstride_data.inbound_source_configs
			WHERE id = $1 AND project_id = $2 AND config = $3
			  AND expires_at > transaction_timestamp()
			FOR SHARE`, source.ID, source.Project, source.snapshot).Scan(&current)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, errDestination
		}
		if err != nil {
			return nil, err
		}
	}
	if source.activation != "" {
		// Ownership may have changed between source lookup and delivery acceptance.
		var current bool
		err := tx.QueryRow(ctx, `
			SELECT true FROM hookstride_data.managed_inbound_authority
			WHERE project_id = $1 AND activation_id = $2
			  AND prepared_allocation_id IS NULL AND expires_at > clock_timestamp()
			FOR SHARE`, source.Project, source.activation).Scan(&current)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, errDestination
		}
		if err != nil {
			return nil, err
		}
	}
	// All inbound callers (including a single message) lock any polling
	// streams in the same order before receipt reservation. A multi-message
	// batch can hold more than one stream; acquiring them up front prevents
	// inverted stream locks across overlapping source batches.
	var destinationIDs []string
	for _, msg := range messages {
		destinationIDs = append(destinationIDs, msg.Destinations...)
	}
	if pollingCommissioned && len(destinationIDs) > 0 {
		rows, err := tx.Query(ctx, `
            SELECT s.destination_id FROM hookstride_data.polling_streams s
            JOIN hookstride_data.destinations d ON d.project_id=s.project_id AND d.id=s.destination_id
            WHERE s.project_id=$1::uuid AND s.destination_id=ANY($2::text[]::uuid[])
                AND d.active AND d.transport='polling' ORDER BY s.destination_id FOR UPDATE OF s
        `, source.Project, destinationIDs)
		if err != nil {
			return nil, err
		}
		for rows.Next() {
		}
		if err := rows.Err(); err != nil {
			return nil, err
		}
	}
	// Lock receipt keys in a consistent order when concurrent batches overlap.
	order := make([]int, len(messages))
	for i := range messages {
		order[i] = i
	}
	sort.SliceStable(order, func(i, j int) bool { return messages[order[i]].Key < messages[order[j]].Key })

	results := make([]inboundResult, len(messages))
	var charged int64
	for _, i := range order {
		result, err := acceptInboundItem(ctx, tx, source, messages[i])
		if err != nil {
			return nil, err
		}
		results[i] = result
		if !result.Duplicate {
			charged++
		}
	}
	if charged != 0 {
		if err := chargeQuota(ctx, tx, source.Project, limit, charged); err != nil {
			return nil, err
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return results, nil
}

func acceptInboundItem(ctx context.Context, tx pgx.Tx, source inboundSource, msg inboundMessage) (inboundResult, error) {
	var result inboundResult
	result.Type = msg.Type
	result.Routed = len(msg.Destinations)
	err := tx.QueryRow(ctx, `INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
 VALUES($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING id::text`, source.Project, source.ID, msg.Key, msg.Fingerprint[:], result.Routed).Scan(&result.ID)
	if errors.Is(err, pgx.ErrNoRows) {
		var digest []byte
		err = tx.QueryRow(ctx, `SELECT id::text,fingerprint,routed FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2 AND external_id=$3`, source.Project, source.ID, msg.Key).Scan(&result.ID, &digest, &result.Routed)
		if err != nil {
			return result, err
		}
		if !bytes.Equal(digest, msg.Fingerprint[:]) {
			return result, errConflict
		}
		result.Duplicate = true
		return result, nil
	}
	if err != nil {
		return result, err
	}
	if result.Routed > 0 {
		rows, err := tx.Query(ctx, `SELECT id::text FROM hookstride_data.destinations WHERE project_id=$1 AND id=ANY($2::text[]::uuid[]) AND active ORDER BY id FOR SHARE`, source.Project, msg.Destinations)
		if err != nil {
			return result, err
		}
		ids, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			return result, err
		}
		if len(ids) != result.Routed {
			return result, errDestination
		}
		items := make([]delivery, 0, len(ids))
		for _, id := range ids {
			items = append(items, delivery{Endpoint: id, Type: msg.Type, Payload: msg.payloadFor(id)})
		}
		_, err = writeOutbox(ctx, tx, source.Project, items, acceptance{Key: "inbound:" + result.ID, SourceID: source.ID})
		if err != nil {
			return result, err
		}
	}
	return result, nil
}
