package main

import (
	"context"
	"errors"
	"os"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	circuitFailureThreshold = 5
	circuitCooldown = 30 * time.Second
)

type circuitPermit struct {
	project, destination string
	generation int64
	probe string
}

func circuitBreakerEnabled() bool {
	return os.Getenv("HOOKSTRIDE_GO_CIRCUIT_BREAKER") == "1"
}

// PostgreSQL is the shared coordination authority. Never hold a connection
// or row lock during the receiver HTTP request.
func (s postgresStore) acquireCircuit(ctx context.Context, project string, job deliveryJob) (*circuitPermit, error) {
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `
		INSERT INTO hookstride_data.destination_circuits(project_id, destination_id)
		VALUES ($1::uuid, $2::uuid) ON CONFLICT DO NOTHING`, project, job.destination); err != nil {
		return nil, err
	}
	permit := &circuitPermit{project: project, destination: job.destination}
	var open, cooling, probing bool
	if err := tx.QueryRow(ctx, `
		SELECT generation, open_until IS NOT NULL,
		       COALESCE(open_until > clock_timestamp(), false),
		       COALESCE(probe_until > clock_timestamp(), false)
		FROM hookstride_data.destination_circuits
		WHERE project_id=$1::uuid AND destination_id=$2::uuid FOR UPDATE`,
		project, job.destination).Scan(&permit.generation, &open, &cooling, &probing); err != nil {
		return nil, err
	}
	if cooling || probing {
		return nil, tx.Commit(ctx)
	}
	// Validate current ownership after locking the circuit row. The probe
	// uses the job's lease deadline, not an independent timer.
	var expires time.Time
	err = tx.QueryRow(ctx, `
		SELECT available_at FROM hookstride_data.delivery_outbox
		WHERE event_id=$1::uuid AND lease_token=$2::uuid
		  AND scope_project=$3::uuid AND scope_destination=$4::uuid
		  AND available_at > clock_timestamp()+$5::interval`,
		job.id, job.lease, project, job.destination, deliveryHTTPTimeout+deliveryDBTimeout+time.Second).Scan(&expires)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if open {
		permit.probe = job.lease
		if _, err := tx.Exec(ctx, `
			UPDATE hookstride_data.destination_circuits
			SET probe_token=$3::uuid, probe_until=$4::timestamptz
			WHERE project_id=$1::uuid AND destination_id=$2::uuid`,
			project, job.destination, job.lease, expires); err != nil {
			return nil, err
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return permit, nil
}

// Only actual receiver failures count. Configuration, proxy infrastructure,
// policy blocks and worker deferrals are not evidence of receiver health.
func circuitSignal(result deliveryResult) int {
	if result.outcome == "deferred" || result.failureType == "network_policy" {
		return 0
	}
	if result.status != nil {
		if retryableHTTPStatus(*result.status) {
			return -1
		}
		return 1
	}
	if result.failureType == "transport_or_unknown" {
		return -1
	}
	return 0
}

// Called in the same transaction as the attempt and outbox result. Generation
// fencing ignores older in-flight completions after a circuit transition.
// Probe ownership also fences an expired or superseded half-open attempt.
func recordCircuitResult(ctx context.Context, tx pgx.Tx, permit *circuitPermit, result deliveryResult) error {
	if permit == nil {
		return nil
	}
	signal := circuitSignal(result)
	if permit.probe != "" {
		var generation int64
		err := tx.QueryRow(ctx, `
			UPDATE hookstride_data.destination_circuits
			SET generation=generation+1,
			    failures=CASE WHEN $5::int=1 THEN 0 ELSE failures END,
			    recovery_failures=CASE WHEN $5::int=1 THEN 0 WHEN $5::int=-1 THEN LEAST(recovery_failures+1,5) ELSE recovery_failures END,
			    open_until=CASE WHEN $5::int=1 THEN NULL ELSE clock_timestamp()+
			        GREATEST($6::interval * (1 << LEAST(recovery_failures+CASE WHEN $5::int=-1 THEN 1 ELSE 0 END,4)), $7::interval) END,
			    probe_token=NULL, probe_until=NULL
			WHERE project_id=$1::uuid AND destination_id=$2::uuid AND generation=$3
			  AND probe_token=$4::uuid RETURNING generation`, permit.project, permit.destination, permit.generation,
			permit.probe, signal, circuitCooldown, result.receiverRetryAfter).Scan(&generation)
		if errors.Is(err,pgx.ErrNoRows) {return nil}
		if err!=nil || signal!=1 {return err}
		// A non-retryable 4xx can close the circuit without delivering
		// the event. Never label that as successful delivery recovery.
		kind:="circuit_closed"
		if result.outcome=="delivered" && result.status!=nil && *result.status>=200 && *result.status<300 {kind="delivery_recovered"}
		return appendRecoveryNotice(ctx,tx,permit,generation,kind)
	}
	if signal == 0 {
		return nil
	}
	var generation int64
	err := tx.QueryRow(ctx, `
		UPDATE hookstride_data.destination_circuits
		SET failures=CASE WHEN $4::int=1 THEN 0 ELSE failures+1 END,
		    generation=generation+CASE WHEN $4::int=-1 AND failures+1 >= $5 THEN 1 ELSE 0 END,
		    open_until=CASE WHEN $4::int=-1 AND failures+1 >= $5
		                   THEN clock_timestamp()+GREATEST($6::interval,$7::interval) ELSE NULL END
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND generation=$3
		  AND open_until IS NULL RETURNING generation`, permit.project, permit.destination, permit.generation,
		signal, circuitFailureThreshold, circuitCooldown, result.receiverRetryAfter).Scan(&generation)
	if errors.Is(err,pgx.ErrNoRows) {return nil}
	if err!=nil || generation==permit.generation {return err}
	return appendRecoveryNotice(ctx,tx,permit,generation,"circuit_opened")
}
