package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

const destinationConcurrency = 2

// Serialize admission for one destination only. The lease token fences stale
// workers, and a permit expires with its underlying outbox lease.
func (s postgresStore) acquireDestinationPermit(ctx context.Context, project string, job deliveryJob) (bool, error) {
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return false, err
	}
	defer tx.Rollback(ctx)
	var active bool
	err = tx.QueryRow(ctx, `
		SELECT active FROM hookstride_data.destinations
		WHERE project_id=$1::uuid AND id=$2::uuid FOR NO KEY UPDATE`, project, job.destination).Scan(&active)
	if errors.Is(err, pgx.ErrNoRows) || (err == nil && !active) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if _, err := tx.Exec(ctx, `
		DELETE FROM hookstride_data.destination_permits
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND expires_at<=clock_timestamp()`, project, job.destination); err != nil {
		return false, err
	}
	var token string
	err = tx.QueryRow(ctx, `
		INSERT INTO hookstride_data.destination_permits(project_id,destination_id,lease_token,expires_at)
		SELECT $1::uuid,$2::uuid,o.lease_token,o.available_at
		FROM hookstride_data.delivery_outbox o
		WHERE o.event_id=$3::uuid AND o.lease_token=$4::uuid
		  AND o.scope_project=$1::uuid AND o.scope_destination=$2::uuid
		  AND o.available_at > clock_timestamp()+$5::interval
		  AND (SELECT count(*) FROM hookstride_data.destination_permits
		       WHERE project_id=$1::uuid AND destination_id=$2::uuid)<$6
		ON CONFLICT DO NOTHING RETURNING lease_token::text`,
		project, job.destination, job.id, job.lease, deliveryHTTPTimeout+deliveryDBTimeout+time.Second, destinationConcurrency).Scan(&token)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return true, tx.Commit(ctx)
}
