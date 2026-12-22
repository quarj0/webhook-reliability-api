package main

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
)

type destinationScope struct {
	project     string
	destination string
}

type deliveryJob struct {
	id                      string
	destination             string
	config                  []byte
	mtlsRequired            bool
	mtlsWorkspace           string
	mtlsGeneration          string
	autoReplayPolicy        []byte
	autoReplayExpired       bool
	payloadContractSnapshot json.RawMessage
	eventType               string
	payload                 json.RawMessage
	createdAt               time.Time
	lease                   string
	attempt                 int
	eventAgeMS              int64
	dueWaitMS               int64
	reclaimed               bool
	retrySnapshot           json.RawMessage
	retryRevision           *int64
	retryReceiver           []byte
	receiverGeneration      int64
	frozenRetry             *frozenDeliveryRetry
	claimClock              time.Time
}

// Once leased, available_at is the expiry and the job is invisible to other
// claimants until then. There is no database connection held during HTTP.
func (s postgresStore) claimDelivery(ctx context.Context, scope destinationScope, leaseDuration time.Duration) (*deliveryJob, error) {
	return s.claimDeliveryWithCircuit(ctx, scope, leaseDuration, false)
}

func (s postgresStore) claimDeliveryWithCircuit(ctx context.Context, scope destinationScope, leaseDuration time.Duration, circuit bool) (*deliveryJob, error) {
	return s.claimDeliveryWithLimits(ctx, scope, leaseDuration, circuit, false)
}

func (s postgresStore) claimDeliveryWithLimits(ctx context.Context, scope destinationScope, leaseDuration time.Duration, circuit, limited bool) (*deliveryJob, error) {
	return s.claimDeliveryWithAdaptiveLimits(ctx, scope, leaseDuration, circuit, limited, false)
}

func (s postgresStore) claimDeliveryWithAdaptiveLimits(ctx context.Context, scope destinationScope, leaseDuration time.Duration, circuit, limited, adaptive bool) (*deliveryJob, error) {
	return s.claimWithDispatchPolicy(ctx, scope, leaseDuration, circuit, limited, adaptive, false)
}

func (s postgresStore) claimWithDispatchPolicy(ctx context.Context, scope destinationScope, leaseDuration time.Duration, circuit, limited, adaptive, managed bool) (*deliveryJob, error) {
	var job deliveryJob
	scopeFilter := `AND o.scope_destination = $2::uuid AND m.project_id IS NULL`
	var destination *string
	if scope.destination == "" {
		scopeFilter = `AND $2::uuid IS NULL AND p.config_expires_at IS NOT NULL
		      AND m.expires_at > statement_timestamp()`
	} else {
		destination = &scope.destination
	}
	circuitFilter := ""
	if circuit || managed {
		circuitFilter = `AND NOT EXISTS (
		    SELECT 1 FROM hookstride_data.destination_circuits c
		    WHERE c.project_id=o.scope_project AND c.destination_id=o.scope_destination
		      AND (c.open_until > statement_timestamp() OR c.probe_until > statement_timestamp())
		)`
	}
	prelude, join := "", ""
	if managed {
		// Compatibility marker is transaction-local and only emitted by the
		// writer whose next operation reserves the new durable policy.
		prelude = "dispatch_contract AS MATERIALIZED (SELECT set_config('hookstride.dispatch_policy_contract','1',true), set_config('hookstride.retry_snapshot_contract','1',true), set_config('hookstride.receiver_revision_contract','1',true)), "
		join = `CROSS JOIN dispatch_contract
		    LEFT JOIN hookstride_data.destination_delivery_policies q
		       ON (q.project_id,q.destination_id)=(d.project_id,d.id)
		    LEFT JOIN hookstride_data.destination_dispatch_limits l
		       ON (l.project_id,l.destination_id)=(d.project_id,d.id)`
		circuitFilter += ` AND (q.revision IS NULL OR q.handoff_epoch=p.delivery_authority_handoff_epoch)
		    AND m.expires_at>statement_timestamp()
		    AND (l.blocked_until IS NULL OR l.blocked_until<=statement_timestamp())
		    AND (SELECT count(*) FROM hookstride_data.destination_permits dp
		         WHERE dp.project_id=o.scope_project AND dp.destination_id=o.scope_destination
		           AND dp.expires_at>statement_timestamp())
		      < CASE WHEN q.mode='fixed' THEN q.max_concurrency
		             WHEN l.policy_revision IS DISTINCT FROM COALESCE(q.revision,0)
		               OR l.policy_handoff IS DISTINCT FROM p.delivery_authority_handoff_epoch
		             THEN LEAST(2,COALESCE(q.max_concurrency,8))
		             ELSE LEAST(COALESCE(l.concurrency,2),COALESCE(q.max_concurrency,8)) END
		    AND (q.requests IS NULL OR l.next_send_at IS NULL
		      OR l.rate_interval_us IS DISTINCT FROM (q.period_seconds::bigint*1000000 + q.requests-1)/q.requests
		      OR l.next_send_at <= statement_timestamp() + (q.burst-1)*l.rate_interval_us*interval '1 microsecond')`
	} else if adaptive {
		circuitFilter += ` AND NOT EXISTS (SELECT 1 FROM hookstride_data.destination_dispatch_limits l
			WHERE l.project_id=o.scope_project AND l.destination_id=o.scope_destination AND l.blocked_until>statement_timestamp())
			AND (SELECT count(*) FROM hookstride_data.destination_permits dp
			WHERE dp.project_id=o.scope_project AND dp.destination_id=o.scope_destination AND dp.expires_at>statement_timestamp())
			< COALESCE((SELECT l.concurrency FROM hookstride_data.destination_dispatch_limits l
			WHERE l.project_id=o.scope_project AND l.destination_id=o.scope_destination),2)`
	} else if limited {
		circuitFilter += ` AND (SELECT count(*) FROM hookstride_data.destination_permits dp
			WHERE dp.project_id=o.scope_project AND dp.destination_id=o.scope_destination
			AND dp.expires_at>statement_timestamp()) < ` + strconv.Itoa(destinationConcurrency)
	}
	err := s.db.QueryRow(ctx, `
		WITH `+prelude+`candidate AS (
		    SELECT o.event_id, o.available_at AS due_at, o.lease_token IS NOT NULL AS reclaimed,
		           m.config, m.auto_replay_activated_at, COALESCE(m.mtls_required,false) AS mtls_required,
                   COALESCE(m.mtls_workspace::text,'') AS mtls_workspace,
                   COALESCE(m.mtls_generation::text,'') AS mtls_generation
		    FROM hookstride_data.delivery_outbox o
		    JOIN hookstride_data.destinations d
		        ON (d.project_id, d.id) = (o.scope_project, o.scope_destination)
		    JOIN hookstride_data.projects p ON p.id = o.scope_project
		    LEFT JOIN hookstride_data.destination_delivery m
		        ON (m.project_id, m.destination_id) = (d.project_id, d.id)
            `+join+`
		    WHERE o.scope_project = $1::uuid
		      AND o.available_at <= statement_timestamp() AND d.active AND d.transport='http' AND p.active
		      AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
		      `+scopeFilter+` `+circuitFilter+`
		    ORDER BY o.available_at, o.event_id
		    LIMIT 1 FOR UPDATE OF o SKIP LOCKED
		), claimed AS (
		    UPDATE hookstride_data.delivery_outbox o
		    SET lease_token = gen_random_uuid(), available_at = statement_timestamp() + $3::interval
		    FROM candidate c WHERE o.event_id = c.event_id
		    RETURNING o.event_id, o.lease_token, o.completed_attempts, c.due_at, c.reclaimed, c.config, c.auto_replay_activated_at, o.payload_contract_snapshot, o.auto_replay_policy,
                      c.mtls_required,c.mtls_workspace,c.mtls_generation
		)
		UPDATE hookstride_data.events e SET status = 'delivering'
		FROM claimed c WHERE e.id = c.event_id
		RETURNING e.id::text, e.destination_id::text, c.config, e.event_type, e.payload, e.created_at, c.lease_token::text,
		          c.completed_attempts + 1,
		          GREATEST(0, FLOOR(EXTRACT(EPOCH FROM (statement_timestamp() - e.created_at)) * 1000))::bigint,
		          GREATEST(0, FLOOR(EXTRACT(EPOCH FROM (statement_timestamp() - c.due_at)) * 1000))::bigint,
		          c.reclaimed, c.payload_contract_snapshot, c.auto_replay_policy,
                  c.mtls_required,c.mtls_workspace,c.mtls_generation,
		          COALESCE(e.recovery_failed_at + $4::interval <= statement_timestamp(), false)
		          OR (c.auto_replay_policy IS NOT NULL AND (c.auto_replay_activated_at IS NULL
		              OR e.created_at < c.auto_replay_activated_at)),
                  e.retry_snapshot,e.retry_policy_revision,coalesce(e.disposition_receiver_sha256,e.retry_receiver_sha256),
                  coalesce(e.disposition_receiver_generation,e.retry_receiver_generation,0),statement_timestamp()`,
		scope.project, destination, leaseDuration, autoReplayWindow,
	).Scan(&job.id, &job.destination, &job.config, &job.eventType, &job.payload, &job.createdAt, &job.lease, &job.attempt, &job.eventAgeMS, &job.dueWaitMS, &job.reclaimed, &job.payloadContractSnapshot, &job.autoReplayPolicy, &job.mtlsRequired, &job.mtlsWorkspace, &job.mtlsGeneration, &job.autoReplayExpired,
		&job.retrySnapshot, &job.retryRevision, &job.retryReceiver, &job.receiverGeneration, &job.claimClock)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &job, nil
}
