package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

type deliveryResult struct {
	status                *int
	internalPreDispatchUS int64
	receiverResponseUS    *int64
	outcome               string
	retryDelay            time.Duration
}

// A recovered claim replaces its lease token. Only its owner can move the job,
// record the attempt, and publish the resulting status, in one transaction.
func (s postgresStore) finishDelivery(ctx context.Context, job deliveryJob, result deliveryResult) (bool, error) {
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return false, err
	}
	defer tx.Rollback(ctx)

	var owned bool
	err = tx.QueryRow(ctx, `
		SELECT true FROM hookstride_data.delivery_outbox
		WHERE event_id = $1::uuid AND lease_token = $2::uuid FOR UPDATE`,
		job.id, job.lease,
	).Scan(&owned)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	_, err = tx.Exec(ctx, `
		INSERT INTO hookstride_data.delivery_attempts
		    (event_id, attempt_number, http_status, outcome, event_age_ms, internal_pre_dispatch_us, receiver_response_us)
		VALUES ($1::uuid, $2, $3, $4, $5, $6, $7)`,
		job.id, job.attempt, result.status, result.outcome, job.eventAgeMS,
		result.internalPreDispatchUS, result.receiverResponseUS,
	)
	if err != nil {
		return false, err
	}
	status := result.outcome
	if result.outcome == "retry" {
		status = "pending"
		_, err = tx.Exec(ctx, `
			UPDATE hookstride_data.delivery_outbox
			SET lease_token = NULL, completed_attempts = $2, available_at = clock_timestamp() + $3::interval
			WHERE event_id = $1::uuid`, job.id, job.attempt, result.retryDelay)
	} else {
		_, err = tx.Exec(ctx, "DELETE FROM hookstride_data.delivery_outbox WHERE event_id = $1::uuid", job.id)
	}
	if err != nil {
		return false, err
	}
	if _, err := tx.Exec(ctx, "UPDATE hookstride_data.events SET status = $2 WHERE id = $1::uuid", job.id, status); err != nil {
		return false, err
	}
	if err := tx.Commit(ctx); err != nil {
		return false, err
	}
	return true, nil
}
