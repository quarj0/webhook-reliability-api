package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// reserveReceipt serializes retries for this key without blocking other keys.
func reserveReceipt(ctx context.Context, tx pgx.Tx, project string, input acceptance) ([]event, error) {
	tag, err := tx.Exec(ctx, `
		INSERT INTO hookstride_data.acceptance_receipts
		    (project_id, scope, idempotency_key, fingerprint)
		VALUES ($1::uuid, $2, $3, $4)
		ON CONFLICT DO NOTHING`, project, input.Scope, input.Key, input.Fingerprint[:])
	if err != nil {
		return nil, err
	}
	if tag.RowsAffected() == 0 {
		return readReceipt(ctx, tx, project, input)
	}
	return nil, nil
}

func readReceipt(ctx context.Context, tx eventDetailQuerier, project string, input acceptance) ([]event, error) {
	var fingerprint, result []byte
	var databaseNow time.Time
	err := tx.QueryRow(ctx, `
		SELECT fingerprint, result,clock_timestamp() FROM hookstride_data.acceptance_receipts
		WHERE project_id = $1::uuid AND scope = $2 AND idempotency_key = $3`,
		project, input.Scope, input.Key).Scan(&fingerprint, &result, &databaseNow)
	if err != nil {
		return nil, err
	}
	if !bytes.Equal(fingerprint, input.Fingerprint[:]) {
		return nil, errConflict
	}
	var accepted []event
	if err := json.Unmarshal(result, &accepted); err != nil {
		return nil, err
	}
	if len(accepted) == 0 {
		return nil, errors.New("empty acceptance receipt")
	}
	for i := range accepted {
		if accepted[i].Status == heldCreditStatus && accepted[i].CreditHoldExpiresAt != nil && !accepted[i].CreditHoldExpiresAt.After(databaseNow) {
			accepted[i].Status = "expired_for_credits"
		}
	}
	return accepted, nil
}

func saveReceipt(ctx context.Context, tx pgx.Tx, project string, input acceptance, accepted []event) error {
	result, err := json.Marshal(accepted)
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `
		UPDATE hookstride_data.acceptance_receipts SET result = $4::jsonb
		WHERE project_id = $1::uuid AND scope = $2 AND idempotency_key = $3`,
		project, input.Scope, input.Key, result)
	return err
}
