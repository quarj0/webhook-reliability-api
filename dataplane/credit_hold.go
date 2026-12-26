package main

import (
	"context"
	"encoding/json"
	"errors"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

var (
	errCreditHoldFull = errors.New("credit hold buffer full")
	errCreditHoldBusy = errors.New("credit hold capacity is busy")
)

const heldCreditStatus = "held_for_credits"

// Bound exhausted-credit work in each serving process: the ordinary API
// shares its pool with native inbound, and the dedicated mTLS process has
// its own pool and lane. PostgreSQL arbitrates exact limits across the fleet.
type creditHoldWriterLane struct{ active atomic.Int32 }

var processCreditHoldLane creditHoldWriterLane

func (s postgresStore) tryCreditHoldLane() func() {
	return processCreditHoldLane.try(s.db.Stat().MaxConns())
}

func (lane *creditHoldWriterLane) try(writers int32) func() {
	// At the deployed 12 writers that is two slots. Run fewer on small
	// pools, and reserve no hold slot when there is no funded headroom.
	if writers < 2 {
		return nil
	}
	limit := min(2, max(1, writers/6))
	active := lane.active.Load()
	if active >= limit || !lane.active.CompareAndSwap(active, active+1) {
		// Even racing another ready writer is backpressure. Never spin
		// or queue while the caller is retaining a shared writer.
		return nil
	}
	return func() { lane.active.Add(-1) }
}

type creditHold struct {
	id      string
	expires time.Time
}

func creditHoldFailure(err error) error {
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) {
		switch pgErr.Code {
		case "HS429":
			return errQuota
		case "HS430":
			return errCreditHoldFull
		case "HS432":
			return errCreditHoldBusy
		}
	}
	return err
}

// Reserve the bounded workspace buffer only after normal metering rejected
// the authorized transaction. Bound actual canonical JSON expansion, fanout
// and metadata. A batch with zero routed destinations still occupies a slot.
func reserveCreditHold(ctx context.Context, tx pgx.Tx, project string, units, slots int, items []delivery, extraBytes int, activation string) (creditHold, error) {
	var hold creditHold
	raw, err := json.Marshal(items)
	if err != nil {
		return hold, err
	}
	if items == nil {
		raw = []byte("[]")
	}
	var stored int64
	err = tx.QueryRow(ctx, `
		SELECT COALESCE(sum(pg_column_size(item)+octet_length(item::text)+256),0)::bigint
		FROM jsonb_array_elements($1::jsonb) item`, raw).Scan(&stored)
	if err != nil {
		return hold, err
	}
	stored += int64(extraBytes) + int64(units)*256
	err = tx.QueryRow(ctx, `SELECT hold_id::text,deadline FROM
		hookstride_data.reserve_credit_hold($1::uuid,$2,$3,$4,$5,NULLIF($6,'')::uuid)`, project, units, slots, len(items), stored, activation).Scan(&hold.id, &hold.expires)
	return hold, creditHoldFailure(err)
}

func writeCreditHoldEvents(ctx context.Context, tx pgx.Tx, project string, items []delivery, input acceptance, hold creditHold) ([]event, error) {
	if len(items) == 0 {
		return nil, nil
	}
	raw, err := json.Marshal(items)
	if err != nil {
		return nil, err
	}
	rows, err := tx.Query(ctx, `
		INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,idempotency_key,source_id,
		    status,credit_hold_id,credit_hold_expires_at)
		SELECT $1::uuid,d.id,items.event_type,COALESCE(items.payload,'null'::jsonb),
		    NULLIF($3,''),NULLIF($4,'')::uuid,'held_for_credits',$5::uuid,$6
		FROM jsonb_to_recordset($2::jsonb) AS items(endpoint uuid,event_type text,payload jsonb)
		JOIN hookstride_data.destinations d ON d.project_id=$1::uuid AND d.id=items.endpoint AND d.active
		JOIN hookstride_data.projects p ON p.id=d.project_id
		WHERE d.transport='http' OR (d.transport='polling' AND p.polling_admission_epoch IS NOT NULL AND EXISTS (
			SELECT 1 FROM hookstride_data.polling_streams s WHERE s.project_id=d.project_id AND s.destination_id=d.id))
		RETURNING id::text,destination_id::text,event_type,status,created_at,credit_hold_expires_at
	`, project, raw, input.Key, input.SourceID, hold.id, hold.expires)
	if err != nil {
		return nil, err
	}
	accepted, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (event, error) {
		var e event
		err := row.Scan(&e.ID, &e.Endpoint, &e.Type, &e.Status, &e.createdAt, &e.CreditHoldExpiresAt)
		return e, err
	})
	if err != nil {
		return nil, err
	}
	if len(accepted) != len(items) {
		return nil, errDestination
	}
	if input.WithDetail {
		accepted[0].payload = items[0].Payload
	}
	return accepted, nil
}

func holdOutbound(ctx context.Context, tx pgx.Tx, project string, items []delivery, input acceptance) ([]event, error) {
	hold, err := reserveCreditHold(ctx, tx, project, len(items), len(items), items, len(input.Key)+len(input.Scope), "")
	if err != nil {
		return nil, err
	}
	accepted, err := writeCreditHoldEvents(ctx, tx, project, items, input, hold)
	if err != nil {
		return nil, err
	}
	if input.Key != "" {
		_, err = tx.Exec(ctx, `UPDATE hookstride_data.acceptance_receipts SET credit_hold_id=$4::uuid
			WHERE project_id=$1::uuid AND scope=$2 AND idempotency_key=$3`, project, input.Scope, input.Key, hold.id)
		if err != nil {
			return nil, err
		}
		if err = saveReceipt(ctx, tx, project, input, accepted); err != nil {
			return nil, err
		}
	}
	return accepted, nil
}

func hasCreditHold(accepted []event) bool {
	for _, event := range accepted {
		if event.Status == heldCreditStatus {
			return true
		}
	}
	return false
}
