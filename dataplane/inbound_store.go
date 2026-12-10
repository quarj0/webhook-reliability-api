package main

import (
	"bytes"
	"context"
	"errors"
	"github.com/jackc/pgx/v5"
)

func (s postgresStore) acceptInbound(ctx context.Context, source inboundSource, msg inboundMessage) (inboundResult, error) {
	var result inboundResult
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return result, err
	}
	defer tx.Rollback(ctx)
	var limit *int64
	err = tx.QueryRow(ctx, `SELECT monthly_limit FROM hookstride_data.projects WHERE id=$1 AND active AND ((NOT $2 AND config_expires_at IS NULL) OR config_expires_at>transaction_timestamp()) FOR SHARE`, source.Project, source.snapshot != nil).Scan(&limit)
	if errors.Is(err, pgx.ErrNoRows) {
		return result, errDestination
	}
	if err != nil {
		return result, err
	}
	if source.snapshot != nil {
		var current bool
		err := tx.QueryRow(ctx, `
			SELECT true FROM hookstride_data.inbound_source_configs
			WHERE id = $1 AND project_id = $2 AND config = $3
			  AND expires_at > transaction_timestamp()
			FOR SHARE`, source.ID, source.Project, source.snapshot).Scan(&current)
		if errors.Is(err, pgx.ErrNoRows) {
			return result, errDestination
		}
		if err != nil {
			return result, err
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
			return result, errDestination
		}
		if err != nil {
			return result, err
		}
	}
	result.Type = msg.Type
	result.Routed = len(msg.Destinations)
	err = tx.QueryRow(ctx, `INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,external_id,fingerprint,routed)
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
		return result, tx.Commit(ctx)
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
	if err = chargeQuota(ctx, tx, source.Project, limit, 1); err != nil {
		return result, err
	}
	return result, tx.Commit(ctx)
}
