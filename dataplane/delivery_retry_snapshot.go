package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"math/rand/v2"
	"slices"
	"time"
)

type frozenDeliveryRetry struct {
	Version int    `json:"version"`
	Mode    string `json:"mode"`
	Delays  []int  `json:"delays_seconds"`
	Max     int    `json:"max_attempts"`
	Age     int    `json:"max_age_seconds"`
}

func decodeFrozenDeliveryRetry(snapshot json.RawMessage, revision *int64, destination []byte) (*frozenDeliveryRetry, error) {
	if len(snapshot) == 0 && revision == nil && len(destination) == 0 {
		return nil, nil // Existing R2 event: keep the worker's original retry profile.
	}
	bad := errors.New("invalid frozen delivery retry policy")
	if len(snapshot) == 0 || len(snapshot) > 2048 || revision == nil || *revision < 0 || len(destination) != sha256.Size {
		return nil, bad
	}
	var fields map[string]json.RawMessage
	var policy frozenDeliveryRetry
	if json.Unmarshal(snapshot, &fields) != nil || json.Unmarshal(snapshot, &policy) != nil || policy.Version != 1 {
		return nil, bad
	}
	switch policy.Mode {
	case "standard", "extended":
		if len(fields) != 2 {
			return nil, bad
		}
	case "custom":
		if len(fields) != 5 || len(policy.Delays) < 1 || len(policy.Delays) > 31 ||
			policy.Max != len(policy.Delays)+1 || !slices.IsSorted(policy.Delays) {
			return nil, bad
		}
		var total int
		for _, delay := range policy.Delays {
			if delay < 1 || delay > int(maxDeliveryRetryAfter/time.Second) {
				return nil, bad
			}
			total += delay
		}
		if policy.Age < total || policy.Age > int(extendedRecoveryWindow/time.Second) {
			return nil, bad
		}
	default:
		return nil, bad
	}
	return &policy, nil
}

func (p frozenDeliveryRetry) age() time.Duration {
	switch p.Mode {
	case "custom":
		return time.Duration(p.Age) * time.Second
	case "extended":
		return extendedRecoveryWindow
	default:
		return 0
	}
}

func (p frozenDeliveryRetry) attempts() int {
	switch p.Mode {
	case "custom":
		return p.Max
	case "extended":
		return extendedRecoveryAttempts
	default:
		return len(retrySchedule) + 1
	}
}

// A never-attempted job is not failed because infrastructure kept it waiting.
func (p frozenDeliveryRetry) beforeRetry(attempt int, now, created time.Time) string {
	if attempt <= 1 {
		return ""
	}
	if attempt > p.attempts() {
		return "retry_exhausted"
	}
	if age := p.age(); age != 0 && !now.Before(created.Add(age)) {
		return "retry_age_exhausted"
	}
	return ""
}

func (p frozenDeliveryRetry) classify(r *deliveryResult, attempt int, retryAfter string, at, created time.Time) {
	r.classify(attempt, retryAfter, at)
	if r.outcome == "delivered" || r.outcome == "deferred" {
		return
	}
	if r.failureType == "network_policy" {
		r.terminalReason = "egress_policy"
		return
	}
	if r.status != nil && !retryableHTTPStatus(*r.status) {
		r.terminalReason = "permanent_receiver_response"
		return
	}
	if attempt < 1 || attempt >= p.attempts() {
		r.outcome, r.terminalReason, r.retryDelay = "failed", "retry_exhausted", 0
		return
	}
	// The standard schedule already includes positive jitter and Retry-After.
	// Custom and extended explicitly follow the same conservative semantics.
	if p.Mode != "standard" {
		var base time.Duration
		if p.Mode == "custom" {
			base = time.Duration(p.Delays[attempt-1]) * time.Second
		} else {
			base = retrySchedule[min(attempt, len(retrySchedule))-1]
		}
		r.retryDelay = max(base+rand.N(base/5), requestedDelay(retryAfter, at))
	}
	if age := p.age(); age != 0 && !at.Add(r.retryDelay).Before(created.Add(age)) {
		r.outcome, r.terminalReason, r.retryDelay = "failed", "retry_age_exhausted", 0
		return
	}
	r.outcome = "retry"
}

func frozenReceiverMatches(hash []byte, url string) bool {
	digest := sha256.Sum256([]byte("hookstride:retry-receiver:v1\x00" + url))
	return bytes.Equal(hash, digest[:])
}

func (s postgresStore) verifyFrozenReceiver(ctx context.Context, job deliveryJob, scope destinationScope) (string, time.Time, error) {
	var lease, receiver bool
	var observed time.Time
	err := s.db.QueryRow(ctx, `
		WITH owned AS MATERIALIZED (
		  SELECT d.retry_receiver_sha256 AS digest,d.retry_receiver_generation AS generation FROM hookstride_data.delivery_outbox o
		  JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
		  JOIN hookstride_data.projects p ON p.id=d.project_id
		  WHERE o.event_id=$1::uuid AND o.lease_token=$2::uuid
		    AND o.scope_project=$3::uuid AND o.scope_destination=$4::uuid
		    AND o.available_at>clock_timestamp()+$5::interval
		    AND p.active AND p.config_expires_at>clock_timestamp() AND d.active AND d.transport='http'
		)
		SELECT EXISTS(SELECT 1 FROM owned),EXISTS(SELECT 1 FROM owned WHERE digest=$6::bytea AND ($7::bigint=0 OR generation=$7)),
		       clock_timestamp()`, job.id, job.lease, scope.project, scope.destination,
		deliveryHTTPTimeout+deliveryDBTimeout+time.Second, job.retryReceiver, job.receiverGeneration).Scan(&lease, &receiver, &observed)
	if err != nil {
		return "", time.Time{}, err
	}
	if !lease {
		return "retry_authority_unavailable", observed, nil
	}
	if !receiver {
		return "receiver_identity_changed", observed, nil
	}
	return "", observed, nil
}

func (s postgresStore) retrySnapshotReady(ctx context.Context) bool {
	var ready bool
	err := s.db.QueryRow(ctx, `
		SELECT has_column_privilege(session_user,'hookstride_data.events','terminal_reason','UPDATE')
		  AND has_column_privilege(session_user,'hookstride_data.events','dispatch_block_reason','UPDATE')
		  AND NOT has_column_privilege(session_user,'hookstride_data.events','retry_snapshot','UPDATE')
		  AND EXISTS(SELECT 1 FROM pg_trigger
		        WHERE tgrelid='hookstride_data.delivery_outbox'::regclass
		          AND tgname='outbox_retry_snapshot_compatibility'
		          AND tgtype=19 AND tgenabled IN ('O','A')
		          AND tgfoid='hookstride_data.require_retry_snapshot_worker()'::regprocedure)
		  AND EXISTS(SELECT 1 FROM pg_trigger
		        WHERE tgrelid='hookstride_data.delivery_outbox'::regclass
		          AND tgname='outbox_receiver_revision_compatibility'
		          AND tgtype=19 AND tgenabled IN ('O','A')
		          AND tgfoid='hookstride_data.require_receiver_revision_worker()'::regprocedure)`).Scan(&ready)
	return err == nil && ready
}
