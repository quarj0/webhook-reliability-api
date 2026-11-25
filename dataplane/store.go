package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

//go:embed schema.sql
var schema string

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
		FROM hookstride_data.api_keys k JOIN hookstride_data.projects p ON p.id = k.project_id
		WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
		  AND (k.expires_at IS NULL OR k.expires_at > transaction_timestamp())
		FOR SHARE OF k, p`, key[:]).Scan(&project, &limit)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, false, errAuthorization
	}
	if err != nil {
		return nil, false, err
	}

	if input.Key != "" {
		tag, err := tx.Exec(ctx, `
			INSERT INTO hookstride_data.acceptance_receipts
			    (project_id, scope, idempotency_key, fingerprint)
			VALUES ($1::uuid, $2, $3, $4)
			ON CONFLICT DO NOTHING`, project, input.Scope, input.Key, input.Fingerprint[:])
		if err != nil {
			return nil, false, err
		}
		if tag.RowsAffected() == 0 {
			var fingerprint, result []byte
			err := tx.QueryRow(ctx, `
				SELECT fingerprint, result FROM hookstride_data.acceptance_receipts
				WHERE project_id = $1::uuid AND scope = $2 AND idempotency_key = $3`,
				project, input.Scope, input.Key).Scan(&fingerprint, &result)
			if err != nil {
				return nil, false, err
			}
			if !bytes.Equal(fingerprint, input.Fingerprint[:]) {
				return nil, false, errConflict
			}
			var accepted []event
			if err := json.Unmarshal(result, &accepted); err != nil {
				return nil, false, err
			}
			return accepted, true, tx.Commit(ctx)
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

	usage, err := tx.Exec(ctx, `
		INSERT INTO hookstride_data.monthly_usage (project_id, month, accepted)
		SELECT $1::uuid, date_trunc('month', transaction_timestamp() AT TIME ZONE 'UTC')::date, $2::bigint
		WHERE $3::bigint IS NULL OR $2 <= $3
		ON CONFLICT (project_id, month) DO UPDATE SET accepted = monthly_usage.accepted + excluded.accepted
		WHERE $3::bigint IS NULL OR monthly_usage.accepted <= $3 - excluded.accepted`,
		project, int64(len(input.Deliveries)), limit)
	if err != nil {
		return nil, false, err
	}
	if usage.RowsAffected() == 0 {
		return nil, false, errQuota
	}

	data, err := json.Marshal(input.Deliveries)
	if err != nil {
		return nil, false, err
	}
	rows, err = tx.Query(ctx, `
		WITH inserted AS (
		    INSERT INTO hookstride_data.events (project_id, destination_id, event_type, payload)
		    SELECT $1::uuid, endpoint, event_type, COALESCE(payload, 'null'::jsonb)
		    FROM jsonb_to_recordset($2::jsonb) AS d(endpoint uuid, event_type text, payload jsonb)
		    RETURNING id, destination_id, event_type, status
		), queued AS (
		    INSERT INTO hookstride_data.delivery_outbox (event_id)
		    SELECT id FROM inserted
		    RETURNING event_id
		)
		SELECT id::text, destination_id::text, event_type, status
		FROM inserted JOIN queued ON event_id = id
		ORDER BY destination_id`, project, data)
	if err != nil {
		return nil, false, err
	}
	accepted, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (event, error) {
		var record event
		err := row.Scan(&record.ID, &record.Endpoint, &record.Type, &record.Status)
		return record, err
	})
	if err != nil {
		return nil, false, err
	}
	if len(accepted) != len(input.Deliveries) {
		return nil, false, fmt.Errorf("incomplete durable enqueue")
	}
	if input.Key != "" {
		result, err := json.Marshal(accepted)
		if err != nil {
			return nil, false, err
		}
		_, err = tx.Exec(ctx, `
			UPDATE hookstride_data.acceptance_receipts SET result = $4::jsonb
			WHERE project_id = $1::uuid AND scope = $2 AND idempotency_key = $3`,
			project, input.Scope, input.Key, result)
		if err != nil {
			return nil, false, err
		}
	}
	return accepted, false, tx.Commit(ctx)
}

func (s postgresStore) lookup(ctx context.Context, digest [32]byte, id string) (event, error) {
	var record event
	err := s.db.QueryRow(ctx, `
		SELECT e.id::text, e.destination_id::text, e.event_type, e.status
		FROM hookstride_data.api_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		JOIN hookstride_data.events e ON e.project_id = p.id
		WHERE k.digest = $1 AND e.id = $2::uuid AND p.active AND k.revoked_at IS NULL
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())`,
		digest[:], id).Scan(&record.ID, &record.Endpoint, &record.Type, &record.Status)
	if errors.Is(err, pgx.ErrNoRows) {
		return event{}, errNotFound
	}
	return record, err
}

func fingerprint(items []delivery) ([32]byte, error) {
	raw, err := json.Marshal(items)
	return sha256.Sum256(raw), err
}
