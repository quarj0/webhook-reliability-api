package main

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
)

// finishDelivery may substitute this for legacy replay only after startup
// verifies the restricted function, projection, and worker capability. It
// must run after recording the receiver attempt, before relinquishing lease.
func advanceCommissionedLeaseReplay(ctx context.Context, tx pgx.Tx, job deliveryJob, retryAfter time.Duration) (bool, error) {
	seconds := max(0, min(int64(retryAfter/time.Second), 3600))
	var changed bool
	err := tx.QueryRow(ctx, `SELECT hookstride_data.advance_lease_replay($1::uuid,$2::uuid,$3::integer)`,
		job.id, job.lease, int32(seconds)).Scan(&changed)
	return changed, err
}
