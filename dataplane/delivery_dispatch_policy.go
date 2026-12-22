package main

import (
	"bytes"
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

type managedDispatch struct {
	circuit *circuitPermit
	reason  string
	delay   time.Duration
}

// Retain outstanding virtual request debt on a rate edit without restoring a
// burst or shortening receiver backpressure. The database owns the clock.
func repriceDispatchDebt(now, cursor time.Time, previousUS, intervalUS int64) time.Time {
	if intervalUS > 0 && previousUS > 0 && previousUS != intervalUS && cursor.After(now) {
		debt := cursor.Sub(now)
		oldInterval := time.Duration(previousUS) * time.Microsecond
		units := int64(1 + (debt-1)/oldInterval)
		// Accepted policy has burst <= 8. Bound corrupted or implausible debt.
		cursor = now.Add(time.Duration(min(units, 8)*intervalUS) * time.Microsecond)
	}
	return cursor
}

func dispatchPace(now, cursor time.Time, intervalUS int64, burst int) (time.Time, time.Duration) {
	if intervalUS == 0 {
		return cursor, 0
	}
	interval := time.Duration(intervalUS) * time.Microsecond
	if due := cursor.Add(-time.Duration(burst-1) * interval); due.After(now) {
		return cursor, due.Sub(now)
	}
	if cursor.Before(now) {
		cursor = now
	}
	return cursor.Add(interval), 0
}

// Lock order matches finalization: outbox -> destination dispatch row ->
// circuit. This transaction contains no network operations. No rate slot,
// concurrency permit or half-open probe survives a denied reservation.
func (s postgresStore) reserveManagedDispatch(ctx context.Context, project string, job deliveryJob) (managedDispatch, error) {
	denied := managedDispatch{reason: "destination_concurrency", delay: deliveryPollInterval}
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return denied, err
	}
	defer tx.Rollback(ctx)
	// The scoped fleet publisher takes this same project's write lock before
	// replacing settings. A snapshot cannot race committed policy changes.
	var authority *string
	err = tx.QueryRow(ctx, `SELECT hookstride_data.lock_destination_dispatch_authority($1::uuid)`, project).Scan(&authority)
	if err != nil {
		return denied, err
	}
	if authority == nil {
		return denied, nil
	}
	var expires time.Time
	err = tx.QueryRow(ctx, `
		WITH owned AS MATERIALIZED (
		    SELECT o.available_at FROM hookstride_data.delivery_outbox o
		    WHERE o.event_id=$1::uuid AND o.lease_token=$2::uuid
		      AND o.scope_project=$3::uuid AND o.scope_destination=$4::uuid FOR UPDATE
		)
		SELECT available_at FROM owned WHERE available_at>clock_timestamp()+$5::interval`,
		job.id, job.lease, project, job.destination,
		deliveryHTTPTimeout+deliveryDBTimeout+time.Second).Scan(&expires)
	if errors.Is(err, pgx.ErrNoRows) {
		return denied, nil
	}
	if err != nil {
		return denied, err
	}
	if _, err = tx.Exec(ctx, `
		INSERT INTO hookstride_data.destination_dispatch_limits(project_id,destination_id)
		VALUES($1::uuid,$2::uuid) ON CONFLICT DO NOTHING`, project, job.destination); err != nil {
		return denied, err
	}

	var mode, handoff, stateHandoff string
	var cap, capacity, burst, running int
	var intervalUS, previousUS, revision, stateRevision, generation int64
	var now, cursor time.Time
	var blocked *time.Time
	var exact bool
	var receiverHash []byte
	var receiverGeneration int64
	err = tx.QueryRow(ctx, `
		SELECT l.concurrency,l.generation,l.policy_revision,COALESCE(l.policy_handoff::text,''),
		       COALESCE(l.next_send_at,'epoch'),COALESCE(l.rate_interval_us,0),l.blocked_until,
		       COALESCE(q.mode,'adaptive'),COALESCE(q.max_concurrency,8),COALESCE(q.revision,0),
		       COALESCE(q.handoff_epoch=p.delivery_authority_handoff_epoch, q.revision IS NULL),
		       COALESCE(p.delivery_authority_handoff_epoch::text,''),
		       COALESCE((q.period_seconds::bigint*1000000 + q.requests - 1) / q.requests,0),
		       COALESCE(q.burst,1),d.retry_receiver_sha256,d.retry_receiver_generation
		FROM hookstride_data.destination_dispatch_limits l
		JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(l.project_id,l.destination_id)
		JOIN hookstride_data.projects p ON p.id=d.project_id
		JOIN hookstride_data.destination_delivery m ON (m.project_id,m.destination_id)=(d.project_id,d.id)
		LEFT JOIN hookstride_data.destination_delivery_policies q ON (q.project_id,q.destination_id)=(d.project_id,d.id)
		WHERE l.project_id=$1::uuid AND l.destination_id=$2::uuid
		  AND d.active AND d.transport='http' AND p.active
		  AND m.expires_at>clock_timestamp() AND p.config_expires_at>clock_timestamp()
		FOR UPDATE OF l`, project, job.destination).Scan(
		&capacity, &generation, &stateRevision, &stateHandoff, &cursor, &previousUS, &blocked,
		&mode, &cap, &revision, &exact, &handoff, &intervalUS, &burst, &receiverHash, &receiverGeneration)
	if errors.Is(err, pgx.ErrNoRows) || (err == nil && (!exact || handoff != *authority)) {
		return managedDispatch{reason: "destination_policy_unavailable", delay: time.Second}, nil
	}
	if err != nil {
		return denied, err
	}
	if job.frozenRetry != nil && (!bytes.Equal(job.retryReceiver, receiverHash) ||
		(job.receiverGeneration > 0 && job.receiverGeneration != receiverGeneration)) {
		return managedDispatch{reason: "receiver_identity_changed", delay: infrastructureDelay}, nil
	}
	if err := tx.QueryRow(ctx, `SELECT clock_timestamp(), (SELECT count(*)
		FROM hookstride_data.destination_permits WHERE project_id=$1::uuid
		AND destination_id=$2::uuid AND expires_at>clock_timestamp())`, project, job.destination).Scan(&now, &running); err != nil {
		return denied, err
	}
	if !expires.After(now.Add(deliveryHTTPTimeout + deliveryDBTimeout + time.Second)) {
		return denied, nil
	}
	reset := revision != stateRevision || handoff != stateHandoff
	adaptive := min(capacity, cap)
	if reset {
		adaptive = min(2, cap)
		generation++
		cursor = repriceDispatchDebt(now, cursor, previousUS, intervalUS)
		// Preserve repriced debt even when this request cannot send. This
		// changes only the policy epoch; it does not spend a rate/probe slot.
		if _, err = tx.Exec(ctx, `
			UPDATE hookstride_data.destination_dispatch_limits
			SET concurrency=$3,generation=$4,policy_revision=$5,policy_handoff=$6::uuid,successes=0,
			    next_send_at=CASE WHEN $7::bigint>0 THEN $8::timestamptz ELSE next_send_at END,
			    rate_interval_us=CASE WHEN $7::bigint>0 THEN $7 ELSE rate_interval_us END
			WHERE project_id=$1::uuid AND destination_id=$2::uuid`,
			project, job.destination, adaptive, generation, revision, handoff, intervalUS, cursor); err != nil {
			return denied, err
		}
	}
	finishDenial := func(result managedDispatch) (managedDispatch, error) {
		if reset {
			return result, tx.Commit(ctx)
		}
		return result, nil
	}
	if blocked != nil && blocked.After(now) {
		return finishDenial(managedDispatch{reason: "destination_backpressure", delay: blocked.Sub(now)})
	}
	limit := adaptive
	if mode == "fixed" {
		limit = cap
	}
	if running >= limit {
		return finishDenial(denied)
	}
	next, delay := dispatchPace(now, cursor, intervalUS, burst)
	if delay > 0 {
		return finishDenial(managedDispatch{reason: "destination_rate", delay: delay})
	}
	circuit, wait, err := acquireCircuitForLease(ctx, tx, project, job, expires)
	if err != nil {
		return denied, err
	}
	if circuit == nil {
		return finishDenial(managedDispatch{reason: "circuit_open", delay: max(deliveryPollInterval, wait)})
	}
	if _, err = tx.Exec(ctx, `
		DELETE FROM hookstride_data.destination_permits
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND expires_at<=clock_timestamp()`, project, job.destination); err != nil {
		return denied, err
	}
	if _, err = tx.Exec(ctx, `
		INSERT INTO hookstride_data.destination_permits(project_id,destination_id,lease_token,expires_at,generation)
		VALUES($1::uuid,$2::uuid,$3::uuid,$4,$5)`, project, job.destination, job.lease, expires, generation); err != nil {
		return denied, err
	}
	if intervalUS > 0 {
		if _, err = tx.Exec(ctx, `
			UPDATE hookstride_data.destination_dispatch_limits
			SET next_send_at=$3,rate_interval_us=$4
			WHERE project_id=$1::uuid AND destination_id=$2::uuid`,
			project, job.destination, next, intervalUS); err != nil {
			return denied, err
		}
	}
	return managedDispatch{circuit: circuit}, tx.Commit(ctx)
}

func (s postgresStore) dispatchPolicyReady(ctx context.Context) bool {
	var ready bool
	err := s.db.QueryRow(ctx, `
		SELECT has_table_privilege(session_user,'hookstride_data.destination_delivery_policies','SELECT')
		    AND has_function_privilege(session_user,'hookstride_data.lock_destination_dispatch_authority(uuid)','EXECUTE')
		    AND NOT has_table_privilege(session_user,'hookstride_data.destination_delivery_policies','INSERT,UPDATE,DELETE,TRUNCATE')
		    AND EXISTS(SELECT 1 FROM pg_trigger
		        WHERE tgrelid='hookstride_data.delivery_outbox'::regclass
		          AND tgname='outbox_dispatch_policy_claim_version'
		          AND tgtype=19 AND tgenabled IN ('A','O')
		          AND tgfoid='hookstride_data.check_dispatch_policy_claim_version()'::regprocedure)`).Scan(&ready)
	return err == nil && ready
}
