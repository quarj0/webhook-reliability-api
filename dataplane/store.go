package main

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

var (
	errAuthorization = errors.New("invalid API key")
	errDestination   = errors.New("destination is unavailable")
	errConflict      = errors.New("idempotency key was used with different data")
	errQuota         = errors.New("monthly quota exceeded")
	errNotFound      = errors.New("event not found")
)

type delivery struct {
	Endpoint string          `json:"endpoint"`
	Type     string          `json:"event_type"`
	Payload  json.RawMessage `json:"payload"`
}

type event struct {
	ID       string `json:"id"`
	Endpoint string `json:"endpoint"`
	Type     string `json:"event_type"`
	Status   string `json:"status"`
}

type acceptance struct {
	Scope       string
	Key         string
	Fingerprint [32]byte
	Deliveries  []delivery
}

type postgresStore struct {
	db *pgxpool.Pool
}

func (s postgresStore) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return nil, false, err
	}
	defer tx.Rollback(ctx)

	var project string
	var limit *int64
	err = tx.QueryRow(ctx, `
		SELECT p.id::text, p.monthly_limit
		FROM hookstride_data.projects p JOIN hookstride_data.api_keys k ON k.project_id = p.id
		WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > transaction_timestamp())
		  AND (k.expires_at IS NULL OR k.expires_at > transaction_timestamp())
		FOR SHARE OF p, k`, key[:]).Scan(&project, &limit)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, false, errAuthorization
	}
	if err != nil {
		return nil, false, err
	}

	if input.Key != "" {
		prior, err := reserveReceipt(ctx, tx, project, input)
		if err != nil {
			return nil, false, err
		}
		if prior != nil {
			return prior, true, tx.Commit(ctx)
		}
	}

	endpoints := make([]string, len(input.Deliveries))
	for i, item := range input.Deliveries {
		endpoints[i] = item.Endpoint
	}
	// Hold destination state stable during acceptance, with a deterministic lock order.
	rows, err := tx.Query(ctx, `
		SELECT id::text FROM hookstride_data.destinations
		WHERE project_id = $1::uuid AND id = ANY($2::text[]::uuid[]) AND active
		ORDER BY id FOR SHARE`, project, endpoints)
	if err != nil {
		return nil, false, err
	}
	destinations, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, false, err
	}
	if len(destinations) != len(endpoints) {
		return nil, false, errDestination
	}

	if err := chargeQuota(ctx, tx, project, limit, int64(len(input.Deliveries))); err != nil {
		return nil, false, err
	}
	accepted, err := writeOutbox(ctx, tx, project, input.Deliveries)
	if err != nil {
		return nil, false, err
	}
	if input.Key != "" {
		if err := saveReceipt(ctx, tx, project, input, accepted); err != nil {
			return nil, false, err
		}
	}
	return accepted, false, tx.Commit(ctx)
}
