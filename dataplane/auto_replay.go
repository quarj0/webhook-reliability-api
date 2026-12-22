package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	autoReplayWindow = 48 * time.Hour
	autoReplayDelay = 10 * time.Second
)

func replayableReceiverOutage(result deliveryResult) bool {
	return result.outcome == "failed" && result.failureType == "receiver_http" &&
		result.status != nil && *result.status >= 500 && *result.status < 600
}

func confirmedReplayRecovery(result deliveryResult) bool {
	return result.outcome == "delivered" && result.status != nil && *result.status >= 200 && *result.status < 300
}

// Requeue the original ID, retaining its complete attempt history and metering.
func advanceAutoReplay(ctx context.Context, tx pgx.Tx, job deliveryJob, result deliveryResult, project, destination string) error {
	outage, recovered := replayableReceiverOutage(result), confirmedReplayRecovery(result)
	if len(result.autoReplayPolicy) != 32 || (!outage && !recovered) || (outage && len(job.autoReplayPolicy) != 0) {
		return nil
	}
	// A recent real 2xx must be from work claimed after the terminal failure,
	// not a slow concurrent delivery that was already in flight.
	const eligible = `
		  e.recovery_policy=$3 AND e.status='failed' AND e.terminal_reason IS NULL AND e.recovery_replayed_at IS NULL
		  AND e.recovery_replay_count=0
		  AND e.recovery_failed_at>=clock_timestamp()-$4::interval
		  AND e.recovery_due_at<=clock_timestamp()
		  AND e.recovery_failed_at < (SELECT available_at-$6::interval
		    FROM hookstride_data.delivery_outbox WHERE event_id=$5::uuid)`
	args := []any{project, destination, result.autoReplayPolicy, autoReplayWindow, job.id, deliveryLease}
	if recovered {
		var pending bool
		err := tx.QueryRow(ctx, `SELECT EXISTS (
			SELECT FROM hookstride_data.events e
			WHERE e.project_id=$1::uuid AND e.destination_id=$2::uuid AND `+eligible+`)`, args...).Scan(&pending)
		if err != nil || !pending {
			return err
		}
	}
	// Use the policy authenticated by the dispatched configuration, not its
	// nonce-randomized ciphertext. The digest rejects a projection left behind
	// by a pre-upgrade writer that replaced only the ciphertext.
	var activatedAt time.Time
	err := tx.QueryRow(ctx, `
		SELECT m.auto_replay_activated_at FROM hookstride_data.destination_delivery m
		JOIN hookstride_data.projects p ON p.id=m.project_id
		JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(m.project_id,m.destination_id)
		WHERE m.project_id=$1::uuid AND m.destination_id=$2::uuid
		  AND m.auto_replay_policy=$3 AND m.auto_replay_config_digest=sha256(m.config)
		  AND m.auto_replay_activated_at IS NOT NULL
		  AND m.expires_at>clock_timestamp() AND d.active AND p.active
		  AND p.config_expires_at>clock_timestamp()
		FOR UPDATE OF m`, project, destination, result.autoReplayPolicy).Scan(&activatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	if outage {
		if job.createdAt.Before(activatedAt) {
			return nil // A policy change must not enroll deliveries from its predecessor.
		}
		_, err := tx.Exec(ctx, `
			UPDATE hookstride_data.events e
			SET recovery_policy=$2, recovery_failed_at=clock_timestamp(),
			    recovery_snapshot=o.payload_contract_snapshot,
			    recovery_due_at=clock_timestamp()+$4::interval
			FROM hookstride_data.delivery_outbox o
			WHERE e.id=$1::uuid AND o.event_id=e.id AND o.lease_token=$3::uuid
			  AND e.replayed_from IS NULL AND e.recovery_replayed_at IS NULL
			  AND e.recovery_replay_count=0`,
			job.id, result.autoReplayPolicy, job.lease, result.receiverRetryAfter)
		return err
	}
	var source string
	err = tx.QueryRow(ctx, `
		SELECT e.id::text FROM hookstride_data.events e
		WHERE e.project_id=$1::uuid AND e.destination_id=$2::uuid AND `+eligible+`
		  AND e.created_at >= $7::timestamptz
		  AND NOT EXISTS (SELECT FROM hookstride_data.delivery_outbox o
		    WHERE o.scope_project=e.project_id AND o.scope_destination=e.destination_id
		      AND o.auto_replay_policy IS NOT NULL AND o.event_id<>$5::uuid)
		  AND NOT EXISTS (SELECT FROM hookstride_data.events manual
		    WHERE manual.project_id=e.project_id AND manual.replayed_from=e.id)
		ORDER BY e.recovery_failed_at, e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED`, append(args, activatedAt)...).Scan(&source)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	// A fresh statement sees a manual replay that committed before our
	// source lock. A manual replay waiting on that lock sees pending.
	_, err = tx.Exec(ctx, `
		WITH selected AS (
		  UPDATE hookstride_data.events e
		  SET status='pending', recovery_replayed_at=clock_timestamp(),
		      recovery_replay_count=e.recovery_replay_count+1
		  WHERE e.id=$1::uuid AND e.project_id=$3::uuid AND e.destination_id=$4::uuid
		    AND e.status='failed' AND e.terminal_reason IS NULL
		    AND e.recovery_replayed_at IS NULL AND e.recovery_replay_count=0
		    AND e.recovery_failed_at>clock_timestamp()-$5::interval
		    AND NOT EXISTS (SELECT FROM hookstride_data.events manual
		      WHERE manual.project_id=e.project_id AND manual.replayed_from=e.id)
		  RETURNING e.id,e.project_id,e.destination_id,e.recovery_snapshot,e.recovery_policy
		)
		INSERT INTO hookstride_data.delivery_outbox (
		  event_id,scope_project,scope_destination,completed_attempts,available_at,
		  payload_contract_snapshot,auto_replay_policy
		)
		SELECT e.id,e.project_id,e.destination_id,
		  (SELECT max(attempt_number) FROM hookstride_data.delivery_attempts WHERE event_id=e.id),
		  clock_timestamp()+$2::interval,e.recovery_snapshot,e.recovery_policy
		FROM selected e`, source, autoReplayDelay, project, destination, autoReplayWindow)
	return err
}
