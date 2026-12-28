package main

import (
	"context"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// A separate execute-only pool; never pass the privileged intake/sync store
// to a public polling handler. Public registration remains dormant until
// commissioning and gateway acceptance are complete.
type pollingRuntimeStore struct {
	db *pgxpool.Pool
}

func (s pollingRuntimeStore) poll(ctx context.Context, digest [32]byte, target pollingTarget, limit int) ([]pollingEvent, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
		SELECT item_position,item_event_id::text,item_event_type,item_payload,item_created_at
		FROM hookstride_data.poll_runtime_batch($1,$2::uuid,$3::uuid,$4::uuid,$5,$6)
		ORDER BY item_position
	`, digest[:], target.project, target.destination, target.consumer, limit, defaultMaxPollBatchBytes)
	if err != nil {
		return nil, err
	}
	result, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (pollingEvent, error) {
		var item pollingEvent
		err := row.Scan(&item.Position, &item.ID, &item.Type, &item.Payload, &item.Created)
		return item, err
	})
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func (s pollingRuntimeStore) acknowledgePoll(ctx context.Context, digest [32]byte, target pollingTarget, position int64) (int64, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return 0, err
	}
	defer tx.Rollback(ctx)
	var acknowledged int64
	err = tx.QueryRow(ctx, `SELECT hookstride_data.poll_runtime_ack($1,$2::uuid,$3::uuid,$4::uuid,$5)`,
		digest[:], target.project, target.destination, target.consumer, position).Scan(&acknowledged)
	if err != nil {
		return 0, err
	}
	if err := tx.Commit(ctx); err != nil {
		return 0, err
	}
	return acknowledged, nil
}
