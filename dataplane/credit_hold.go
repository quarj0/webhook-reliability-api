package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

var errCreditHoldFull = errors.New("credit hold buffer full")

const heldCreditStatus = "held_for_credits"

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
	// Each managed HTTP child also retains a bounded immutable retry snapshot,
	// receiver digest and revision before funding. Reserve physical bytes for
	// these fields in addition to existing payload metadata, not paid units.
	err = tx.QueryRow(ctx, `
		SELECT COALESCE(sum(pg_column_size(item)+octet_length(item::text)+256
		    + CASE WHEN d.retry_receiver_sha256 IS NOT NULL THEN
		        pg_column_size(jsonb_build_object('version',1,'mode','standard')
		            || COALESCE(q.retry_policy,'{}'::jsonb)) + octet_length(d.retry_receiver_sha256) + 64
		        ELSE 0 END),0)::bigint
		FROM jsonb_array_elements($1::jsonb) item
		LEFT JOIN hookstride_data.destinations d
		  ON d.project_id=$2::uuid AND d.id=(item->>'endpoint')::uuid AND d.transport='http'
		LEFT JOIN hookstride_data.destination_delivery_policies q
		  ON (q.project_id,q.destination_id)=(d.project_id,d.id)`,
		raw, project).Scan(&stored)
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
