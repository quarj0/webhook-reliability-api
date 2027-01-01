package main

import (
	"context"
	"errors"
	"time"
)

// Reserve one start immediately before HTTP. A lost reservation can delay
// dispatch, but never gives another worker an extra slot. Receiver backoff
// shares this gate and a rate reservation must never shorten it.
func (s postgresStore) paceDestination(ctx context.Context, scope destinationScope, job deliveryJob, rps int) (time.Duration, error) {
	if rps < 1 || rps > 200 || job.destination != scope.destination {
		return 0, errors.New("invalid destination pacing")
	}
	spacing := destinationSpacing(rps)
	tag, err := s.db.Exec(ctx, `
        INSERT INTO hookstride_data.destination_dispatch_limits AS l
            (project_id,destination_id,blocked_until)
        SELECT o.scope_project,o.scope_destination,clock_timestamp()+$5::interval
        FROM hookstride_data.delivery_outbox o
        JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
        WHERE o.scope_project=$1::uuid AND o.scope_destination=$2::uuid AND d.active
          AND o.event_id=$3::uuid AND o.lease_token=$4::uuid
          AND o.available_at>clock_timestamp()+$6::interval
        ON CONFLICT (project_id,destination_id) DO UPDATE
            SET blocked_until=clock_timestamp()+$5::interval
            WHERE l.blocked_until IS NULL OR l.blocked_until<=clock_timestamp()`,
		scope.project, scope.destination, job.id, job.lease, spacing, deliveryHTTPTimeout+deliveryDBTimeout)
	if err != nil {
		return 0, err
	}
	if tag.RowsAffected() != 1 {
		return spacing, nil
	}
	return 0, nil
}

func destinationSpacing(rps int) time.Duration {
	return time.Duration((1_000_000+rps-1)/rps) * time.Microsecond
}
