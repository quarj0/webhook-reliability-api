package main

import (
	"context"
	"errors"
	"time"
)

var errDeliveryLeaseLost = errors.New("delivery lease unavailable")

const (
	// Destination coordination may need two DB calls before the receiver is
	// reached. A refreshed lease must outlive both the HTTP and commit budgets.
	deliveryDispatchReserve = deliveryHTTPTimeout + deliveryDBTimeout + time.Second
	deliveryPrepareReserve  = deliveryDispatchReserve + 2*deliveryDBTimeout
)

// Refresh once, before acquiring anything with the same expiry. An expired
// token cannot be resurrected even if reclaim has not yet replaced it.
func (s postgresStore) prepareDeliveryLease(ctx context.Context, scope destinationScope, job deliveryJob) (bool, error) {
	var ok bool
	err := s.db.QueryRow(ctx, `
		WITH owned AS MATERIALIZED (
			SELECT o.event_id, o.available_at
			FROM hookstride_data.delivery_outbox o
			WHERE o.event_id=$1::uuid AND o.lease_token=$2::uuid
			  AND o.scope_project=$3::uuid AND o.scope_destination=$4::uuid
			FOR UPDATE OF o
		), live AS MATERIALIZED (
			SELECT event_id,available_at,clock_timestamp() AS checked_at
			FROM owned
		), renewed AS (
			UPDATE hookstride_data.delivery_outbox o
			SET available_at=l.checked_at+$5::interval
			FROM live l WHERE o.event_id=l.event_id
			  AND l.available_at>l.checked_at
			  AND l.available_at<=l.checked_at+$6::interval
			RETURNING 1
		)
		SELECT EXISTS(SELECT FROM renewed)
			OR EXISTS(SELECT FROM live WHERE available_at>checked_at+$6::interval)
	`, job.id, job.lease, scope.project, scope.destination, deliveryLease, deliveryPrepareReserve).Scan(&ok)
	return ok, err
}

// Check immediately before outbound I/O, after configuration and destination
// guards. This does not renew destination permits or half-open probe ownership.
func (s postgresStore) verifyDeliveryDispatchLease(ctx context.Context, scope destinationScope, job deliveryJob, commissioned bool) (bool, error) {
	if scope.destination != job.destination || !uuidPattern.MatchString(scope.project) ||
		!uuidPattern.MatchString(scope.destination) || !uuidPattern.MatchString(job.id) ||
		!uuidPattern.MatchString(job.lease) {
		return false, nil
	}
	authority := ""
	if commissioned {
		authority = "AND p.delivery_authority_login=to_regrole(session_user)::oid" +
			" AND p.delivery_authority_epoch>0" +
			" AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch', true)"
	}
	var ok bool
	err := s.db.QueryRow(ctx, `
		SELECT EXISTS (
			SELECT 1 FROM hookstride_data.delivery_outbox o
			JOIN hookstride_data.projects p ON p.id=o.scope_project
			JOIN hookstride_data.destinations d
			  ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
			WHERE o.event_id=$1::uuid AND o.lease_token=$2::uuid
			  AND o.scope_project=$3::uuid AND o.scope_destination=$4::uuid
			  AND o.available_at>clock_timestamp()+$5::interval
			  AND p.active AND d.active AND d.transport='http'
			  AND (p.config_expires_at IS NULL OR p.config_expires_at>clock_timestamp())
			  `+authority+`
		)
	`, job.id, job.lease, scope.project, scope.destination, deliveryDispatchReserve).Scan(&ok)
	return ok, err
}
