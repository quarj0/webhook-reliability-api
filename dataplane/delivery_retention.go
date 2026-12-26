package main

import (
	"context"
	"log/slog"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	historyPruneInterval                 = 5 * time.Minute
	historyPruneBatchThreshold     int64 = 250
	historyPruneMaxRounds                = 8
	historyPruneTransactionTimeout       = 5 * time.Second
)

type historyPrune func(context.Context, string) (int64, int64, error)

// Keep each transaction's existing SQL scope and age/lease/receipt guards.
// Give every project in this bounded page a transaction before returning to
// a busy one. A full result signals possible remaining work, not permission
// to expand the original eligibility window or to retry failed transactions.
func pruneHistoryPage(ctx context.Context, projects []string, prune historyPrune) {
	pending := append([]string(nil), projects...)
	for range historyPruneMaxRounds {
		next := make([]string, 0, len(pending))
		for _, project := range pending {
			if ctx.Err() != nil {
				return
			}
			sweepCtx, cancel := context.WithTimeout(ctx, historyPruneTransactionTimeout)
			events, receipts, err := prune(sweepCtx, project)
			cancel()
			if err != nil {
				if ctx.Err() == nil {
					slog.Warn("delivery retention failed", "project_id", project)
				}
				continue
			}
			if events != 0 || receipts != 0 {
				slog.Info("delivery history expired", "events", events, "receipts", receipts, "project_id", project)
			}
			if events >= historyPruneBatchThreshold || receipts >= historyPruneBatchThreshold {
				next = append(next, project)
			}
		}
		if len(next) == 0 {
			return
		}
		pending = next
	}
}

func runDeliveryRetention(ctx context.Context, pool *pgxpool.Pool, projects []string, commissioned bool) {
	prune := pruneDeliveryHistory
	if commissioned {
		prune = pruneCommissionedHistory
	}
	// Give the delivery worker first use of its connection pool during startup.
	timer := time.NewTimer(time.Minute)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
			pruneHistoryPage(ctx, projects, func(sweepCtx context.Context, project string) (int64, int64, error) {
				return prune(sweepCtx, pool, project)
			})
			timer.Reset(historyPruneInterval)
		}
	}
}

func pruneDeliveryHistory(ctx context.Context, pool *pgxpool.Pool, project string) (int64, int64, error) {
	tx, err := pool.Begin(ctx)
	if err != nil {
		return 0, 0, err
	}
	defer tx.Rollback(ctx)
	var ids []string
	if err := tx.QueryRow(ctx, `
WITH expired AS MATERIALIZED (
    SELECT e.id
    FROM hookstride_data.events e JOIN hookstride_data.projects p ON p.id = e.project_id
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
        AND d.transport='http'
    LEFT JOIN LATERAL (
        SELECT finished_at FROM hookstride_data.delivery_attempts a
        WHERE a.event_id = e.id ORDER BY attempt_number DESC LIMIT 1
    ) AS last_attempt ON true
    WHERE e.project_id = $1::uuid AND e.status IN ('delivered', 'failed')
      AND e.created_at < statement_timestamp() - make_interval(days => p.log_retention_days)
      AND COALESCE(last_attempt.finished_at, e.created_at)
          < statement_timestamp() - make_interval(days => p.log_retention_days)
      AND NOT EXISTS (SELECT 1 FROM hookstride_data.delivery_outbox o WHERE o.event_id = e.id)
    ORDER BY e.created_at, e.id LIMIT 250 FOR UPDATE OF e SKIP LOCKED
)
SELECT COALESCE(array_agg(id::text), '{}') FROM expired`, project).Scan(&ids); err != nil {
		return 0, 0, err
	}
	// Keep compact receipts independently and give those tied to older
	// pending jobs a full year from the point their payload is first pruned.
	if _, err := tx.Exec(ctx, `
UPDATE hookstride_data.acceptance_receipts r
SET expires_at = GREATEST(r.expires_at, statement_timestamp() + interval '365 days')
WHERE r.project_id = $1::uuid AND EXISTS (
    SELECT 1 FROM hookstride_data.events e
    WHERE e.id = ANY($2::text[]::uuid[]) AND e.project_id = r.project_id
      AND e.idempotency_key = r.idempotency_key
      AND (r.scope = e.destination_id::text OR r.scope = 'fanout'
           OR r.scope = 'replay:' || e.replayed_from::text)
)`, project, ids); err != nil {
		return 0, 0, err
	}
	if _, err := tx.Exec(ctx, "DELETE FROM hookstride_data.delivery_attempts WHERE event_id = ANY($1::text[]::uuid[])", ids); err != nil {
		return 0, 0, err
	}
	events, err := tx.Exec(ctx, "DELETE FROM hookstride_data.events WHERE id = ANY($1::text[]::uuid[])", ids)
	if err != nil {
		return 0, 0, err
	}
	receipts, err := tx.Exec(ctx, `
DELETE FROM hookstride_data.acceptance_receipts r
USING (
    SELECT project_id, scope, idempotency_key
    FROM hookstride_data.acceptance_receipts candidate
    WHERE project_id = $1::uuid AND expires_at <= statement_timestamp()
      AND NOT EXISTS (
          SELECT 1 FROM hookstride_data.events e
          WHERE e.project_id = candidate.project_id AND e.idempotency_key = candidate.idempotency_key
      )
    ORDER BY expires_at LIMIT 250 FOR UPDATE SKIP LOCKED
) expired
WHERE (r.project_id, r.scope, r.idempotency_key) =
      (expired.project_id, expired.scope, expired.idempotency_key)`, project)
	if err != nil {
		return 0, 0, err
	}
	// Compact operational notices obey the project's history retention.
	// Sequence high-water marks are never reused when old rows expire.
	if _, err := tx.Exec(ctx, `
		DELETE FROM hookstride_data.recovery_notices n USING (
		 SELECT candidate.project_id,candidate.sequence
		 FROM hookstride_data.recovery_notices candidate
		 JOIN hookstride_data.projects p ON p.id=candidate.project_id
		 WHERE candidate.project_id=$1::uuid AND candidate.observed_at<
		 statement_timestamp()-make_interval(days=>p.log_retention_days)
		 ORDER BY candidate.observed_at,candidate.sequence LIMIT 250 FOR UPDATE OF candidate SKIP LOCKED
		) expired WHERE (n.project_id,n.sequence)=(expired.project_id,expired.sequence)`, project); err != nil {
		return 0, 0, err
	}
	return events.RowsAffected(), receipts.RowsAffected(), tx.Commit(ctx)
}

func pruneCommissionedHistory(ctx context.Context, pool *pgxpool.Pool, project string) (int64, int64, error) {
	var events, receipts int64
	err := pool.QueryRow(ctx, "SELECT events_deleted, receipts_deleted FROM hookstride_data.prune_commissioned_history($1::uuid)", project).Scan(&events, &receipts)
	return events, receipts, err
}
