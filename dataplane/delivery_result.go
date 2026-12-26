package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

type deliveryResult struct {
	status                                          *int
	internalPreDispatchUS                           int64
	receiverResponseUS                              *int64
	dispatchDurationUS                              *int64
	observedDNSUS, observedConnectUS, observedTLSUS *int64
	observedNetworkPath, observedTLSPeer            string
	observedConnectionReused                        *bool
	requestSigningProtocol                          string
	requestHeaderEvidence                           map[string]string
	responseHeaderEvidence                          map[string]string
	outcome                                         string
	failureType                                     string
	retryDelay                                      time.Duration
	receiverRetryAfter                              time.Duration
	circuit                                         *circuitPermit
	destinationPermit                               bool
	adaptivePermit                                  bool
	terminalNotice                                  bool
	autoReplayPolicy                                []byte
	commissionedReplay                              bool
	commissioned                                    bool
	securityPolicyVersion                           int
}

// A recovered claim replaces its lease token. Only its owner can move the job,
// record the attempt, and publish the resulting status, in one transaction.
func (s postgresStore) finishDelivery(ctx context.Context, job deliveryJob, result deliveryResult) (bool, error) {
	tx, err := s.db.Begin(ctx)
	if err != nil {
		return false, err
	}
	defer tx.Rollback(ctx)

	var project, destination string
	// Qualify expiry after obtaining the row lock. A lease can expire while
	// waiting for another transaction even if its token is still unchanged.
	err = tx.QueryRow(ctx, `
		WITH locked AS MATERIALIZED (
			SELECT scope_project, scope_destination, available_at
			FROM hookstride_data.delivery_outbox
			WHERE event_id = $1::uuid AND lease_token = $2::uuid FOR UPDATE
		)
		SELECT scope_project::text, scope_destination::text FROM locked
		WHERE available_at > clock_timestamp()`,
		job.id, job.lease,
	).Scan(&project, &destination)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if result.adaptivePermit {
		if err := releaseAdaptivePermit(ctx, tx, job, result); err != nil {
			return false, err
		}
	} else if result.destinationPermit {
		if _, err := tx.Exec(ctx, "DELETE FROM hookstride_data.destination_permits WHERE lease_token=$1::uuid", job.lease); err != nil {
			return false, err
		}
	}
	completedAttempts := job.attempt
	if result.outcome == "deferred" {
		completedAttempts--
	} else if err := recordDeliveryAttempt(ctx, tx, job, result); err != nil {
		return false, err
	}
	if err := recordCircuitResult(ctx, tx, result.circuit, result); err != nil {
		return false, err
	}
	if result.commissionedReplay {
		if replayableReceiverOutage(result) || confirmedReplayRecovery(result) {
			if _, err := advanceCommissionedLeaseReplay(ctx, tx, job, result.receiverRetryAfter); err != nil {
				return false, err
			}
		}
	} else if !result.commissioned {
		if err := advanceAutoReplay(ctx, tx, job, result, project, destination); err != nil {
			return false, err
		}
	}
	status := result.outcome
	if result.outcome == "retry" || result.outcome == "deferred" {
		status = "pending"
		_, err = tx.Exec(ctx, `
			UPDATE hookstride_data.delivery_outbox
			SET lease_token = NULL, completed_attempts = $2, available_at = clock_timestamp() + $3::interval
			WHERE event_id = $1::uuid`, job.id, completedAttempts, result.retryDelay)
	} else {
		_, err = tx.Exec(ctx, "DELETE FROM hookstride_data.delivery_outbox WHERE event_id = $1::uuid", job.id)
	}
	if err != nil {
		return false, err
	}
	if _, err := tx.Exec(ctx, "UPDATE hookstride_data.events SET status = $2 WHERE id = $1::uuid", job.id, status); err != nil {
		return false, err
	}
	if status == "failed" && result.terminalNotice && len(job.autoReplayPolicy) == 0 {
		if err := appendDeliveryNotice(ctx, tx, project, destination, nil, "terminal_failure", &job.id); err != nil {
			return false, err
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return false, err
	}
	return true, nil
}

func recordDeliveryAttempt(ctx context.Context, tx pgx.Tx, job deliveryJob, result deliveryResult) error {
	_, err := tx.Exec(ctx, `
		INSERT INTO hookstride_data.delivery_attempts (
		    event_id, attempt_number, http_status, outcome, event_age_ms,
		    internal_pre_dispatch_us, receiver_response_us, due_wait_ms, failure_type, security_policy_version,
            dispatch_duration_us, observed_dns_us, observed_connect_us, observed_tls_us,
            request_signing_protocol, request_header_evidence, response_header_evidence,
            observed_network_path, observed_tls_peer, observed_connection_reused
		)
		VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, NULLIF($9, ''), NULLIF($10, 0), $11, $12, $13, $14, NULLIF($15, ''), $16, $17, NULLIF($18, ''), NULLIF($19, ''), $20)`,
		job.id, job.attempt, result.status, result.outcome, job.eventAgeMS,
		result.internalPreDispatchUS, result.receiverResponseUS, job.dueWaitMS, result.failureType, result.securityPolicyVersion,
		result.dispatchDurationUS, result.observedDNSUS, result.observedConnectUS, result.observedTLSUS,
		result.requestSigningProtocol, result.requestHeaderEvidence, result.responseHeaderEvidence,
		result.observedNetworkPath, result.observedTLSPeer, result.observedConnectionReused,
	)
	return err
}
