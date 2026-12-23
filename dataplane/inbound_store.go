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
	limit, pollingCommissioned, err := lockInboundScope(ctx, tx, source)
	if err != nil {
		return nil, err
	}
	if source.ReferenceRouting {
		if source.activation == "" || source.snapshot == nil {
			return nil, errDestination
		}
		messages, err = routeTrustedInbound(ctx, tx, source, messages)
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

	// The funded path is still atomic. Roll back all new receipt, event,
	// stream and outbox mutations before considering bounded hold storage.
	funded, err := tx.Begin(ctx)
	if err != nil {
		return nil, err
	}
	results, err := writeInboundItems(ctx, funded, source, messages, order, limit)
	if err == nil {
		if err = funded.Commit(ctx); err != nil {
			return nil, err
		}
		return results, tx.Commit(ctx)
	}
	if rollbackErr := funded.Rollback(ctx); rollbackErr != nil {
		return nil, rollbackErr
	}
	if !errors.Is(err, errQuota) {
		return nil, err
	}
	results, err = holdInboundItems(ctx, tx, source, messages, order)
	if err != nil {
		return nil, err
	}
	return results, tx.Commit(ctx)
}

// lockInboundScope is shared by fresh admission and historical receipt
// confirmation. Neither path can trust a stale source snapshot or activation.
func lockInboundScope(ctx context.Context, tx pgx.Tx, source inboundSource) (*int64, bool, error) {
	var limit *int64
	var pollingCommissioned bool
	err := tx.QueryRow(ctx, `SELECT monthly_limit,(environment='production' AND polling_admission_epoch IS NOT NULL) FROM hookstride_data.projects WHERE id=$1 AND active AND ((NOT $2 AND config_expires_at IS NULL) OR config_expires_at>transaction_timestamp()) FOR SHARE`, source.Project, source.snapshot != nil).Scan(&limit, &pollingCommissioned)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, false, errDestination
	}
	if err != nil {
		return nil, false, err
	}
	if source.snapshot != nil {
		var current bool
		err := tx.QueryRow(ctx, `
			SELECT true FROM hookstride_data.inbound_source_configs
			WHERE id = $1 AND project_id = $2 AND config = $3
			  AND expires_at > transaction_timestamp()
			FOR SHARE`, source.ID, source.Project, source.snapshot).Scan(&current)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, false, errDestination
		}
		if err != nil {
			return nil, false, err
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
			return nil, false, errDestination
		}
		if err != nil {
			return nil, false, err
		}
	}
	return limit, pollingCommissioned, nil
}

func writeInboundItems(ctx context.Context, tx pgx.Tx, source inboundSource, messages []inboundMessage, order []int, limit *int64) ([]inboundResult, error) {
	results := make([]inboundResult, len(messages))
	var charged int64
	for _, i := range order {
		result, items, err := reserveInboundItem(ctx, tx, source, messages[i])
		if err != nil {
			return nil, err
		}
		results[i] = result
		if !result.Duplicate {
			charged++
			if len(items) > 0 {
				_, err = writeOutbox(ctx, tx, source.Project, items, acceptance{Key: "inbound:" + result.ID, SourceID: source.ID})
				if err != nil {
					return nil, err
				}
			}
		}
	}
	if charged != 0 {
		if err := chargeQuota(ctx, tx, source.Project, limit, charged); err != nil {
			return nil, err
		}
	}
	return results, nil
}

func holdInboundItems(ctx context.Context, tx pgx.Tx, source inboundSource, messages []inboundMessage, order []int) ([]inboundResult, error) {
	if source.activation == "" {
		return nil, errQuota
	}
	results := make([]inboundResult, len(messages))
	itemGroups := make([][]delivery, len(messages))
	var allItems []delivery
	units, slots, extraBytes := 0, 0, 0
	for _, i := range order {
		result, items, err := reserveInboundItem(ctx, tx, source, messages[i])
		if err != nil {
			return nil, err
		}
		results[i] = result
		if result.Duplicate {
			continue
		}
		units++
		slots += max(1, len(items))
		extraBytes += len(messages[i].Key) + len(messages[i].Type)
		itemGroups[i] = items
		allItems = append(allItems, items...)
	}
	if units == 0 {
		return results, nil
	}
	hold, err := reserveCreditHold(ctx, tx, source.Project, units, slots, allItems, extraBytes, source.activation)
	if err != nil {
		return nil, err
	}
	for _, i := range order {
		result := &results[i]
		if result.Duplicate {
			continue
		}
		_, err = writeCreditHoldEvents(ctx, tx, source.Project, itemGroups[i], acceptance{Key: "inbound:" + result.ID, SourceID: source.ID}, hold)
		if err != nil {
			return nil, err
		}
		_, err = tx.Exec(ctx, `UPDATE hookstride_data.inbound_receipts SET credit_hold_id=$4::uuid,
			credit_hold_status='held_for_credits',credit_hold_expires_at=$5
			WHERE project_id=$1::uuid AND source_id=$2::uuid AND id=$3::uuid`,
			source.Project, source.ID, result.ID, hold.id, hold.expires)
		if err != nil {
			return nil, err
		}
		result.Status = heldCreditStatus
		result.CreditHoldExpiresAt = &hold.expires
	}
	return results, nil
}

func reserveInboundItem(ctx context.Context, tx pgx.Tx, source inboundSource, msg inboundMessage) (inboundResult, []delivery, error) {
	var result inboundResult
	result.Type = msg.Type
	result.Routed = len(msg.Destinations)
	err := tx.QueryRow(ctx, `INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
 VALUES($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING id::text`, source.Project, source.ID, msg.Key, msg.Fingerprint[:], result.Routed).Scan(&result.ID)
	if errors.Is(err, pgx.ErrNoRows) {
		result, err = readInboundItem(ctx, tx, source, msg)
		return result, nil, err
	}
	if err != nil {
		return result, nil, err
	}
	if result.Routed > 0 {
		rows, err := tx.Query(ctx, `SELECT id::text FROM hookstride_data.destinations WHERE project_id=$1 AND id=ANY($2::text[]::uuid[]) AND active ORDER BY id FOR SHARE`, source.Project, msg.Destinations)
		if err != nil {
			return result, nil, err
		}
		ids, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			return result, nil, err
		}
		if len(ids) != result.Routed {
			return result, nil, errDestination
		}
		items := make([]delivery, 0, len(ids))
		for _, id := range ids {
			items = append(items, delivery{Endpoint: id, Type: msg.Type, Payload: msg.payloadFor(id)})
		}
		return result, items, nil
	}
	return result, nil, nil
}

func readInboundItem(ctx context.Context, tx pgx.Tx, source inboundSource, msg inboundMessage) (inboundResult, error) {
	var result inboundResult
	result.Type = msg.Type
	var digest []byte
	err := tx.QueryRow(ctx, "SELECT id::text,fingerprint,routed,COALESCE(CASE WHEN credit_hold_status='held_for_credits' AND credit_hold_expires_at<=clock_timestamp() THEN 'expired_for_credits' ELSE credit_hold_status END,''),credit_hold_expires_at FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2 AND external_id=$3", source.Project, source.ID, msg.Key).Scan(&result.ID, &digest, &result.Routed, &result.Status, &result.CreditHoldExpiresAt)
	if err != nil {
		return result, err
	}
	if !bytes.Equal(digest, msg.Fingerprint[:]) {
		return result, errConflict
	}
	result.Duplicate = true
	return result, nil
}
