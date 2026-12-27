package main

import (
	"context"
	"errors"
	"log/slog"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func versionedReplayInstalled(ctx context.Context, pool *pgxpool.Pool) bool {
	if pool == nil {
		return false
	}
	var installed bool
	err := pool.QueryRow(ctx, `SELECT coalesce(has_function_privilege(
	    to_regprocedure('hookstride_data.refresh_versioned_replay_worker()'), 'EXECUTE'), false)`).Scan(&installed)
	return err == nil && installed
}

func commissionedReplayMode(ctx context.Context, pool *pgxpool.Pool, flag string, fleet bool) (bool, error) {
	// Versioned recovery is a commissioned database capability, not a
	// product environment flag. A missing runtime receipt never authorizes
	// a replay; the actual restricted heartbeat retries independently.
	if (flag == "" || flag == "0" || flag == "1") && fleet && versionedReplayInstalled(ctx, pool) {
		return true, nil
	}
	switch flag {
	case "", "0":
		return false, nil
	case "1":
		if !fleet || pool == nil {
			return false, errors.New("staging auto-replay requires pinned fleet authority")
		}
	default:
		return false, errors.New("invalid staging auto-replay setting")
	}
	var permitted bool
	err := pool.QueryRow(ctx, `
		SELECT current_database() = 'hookstride_go_staging'
		  AND current_user = session_user AND session_user = 'hookstride_go_fleet_worker'
		  AND coalesce(current_setting('hookstride.delivery_epoch', true), '') <> ''
		  AND EXISTS (SELECT FROM pg_roles r WHERE r.rolname = session_user
		      AND NOT (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication))
		  AND coalesce(has_function_privilege(to_regprocedure('hookstride_data.due_scheduled_replay_destinations(uuid,integer)'), 'EXECUTE'), false)
		  AND coalesce(has_function_privilege(to_regprocedure('hookstride_data.reserve_scheduled_replay(uuid,uuid)'), 'EXECUTE'), false)
		  AND coalesce(has_function_privilege(to_regprocedure('hookstride_data.advance_lease_replay(uuid,uuid,integer)'), 'EXECUTE'), false)
		  AND coalesce(has_function_privilege(to_regprocedure('hookstride_data.refresh_staging_replay_worker()'), 'EXECUTE'), false)
		  AND coalesce(has_function_privilege(to_regprocedure('hookstride_data.staging_replay_dispatch_allowed(uuid,uuid)'), 'EXECUTE'), false)
		  AND NOT has_table_privilege('hookstride_data.delivery_outbox', 'INSERT')
		  AND NOT has_column_privilege('hookstride_data.events', 'recovery_replay_count', 'UPDATE')
	`).Scan(&permitted)
	if err != nil || !permitted {
		return false, errors.New("staging auto-replay restricted database capability unavailable")
	}
	return true, nil
}

func refreshReplayWorkerReceipt(ctx context.Context, pool *pgxpool.Pool) error {
	var allowed bool
	query := "SELECT hookstride_data.refresh_staging_replay_worker()"
	if versionedReplayInstalled(ctx, pool) {
		query = "SELECT hookstride_data.refresh_versioned_replay_worker()"
	}
	if err := pool.QueryRow(ctx, query).Scan(&allowed); err != nil || !allowed {
		return errors.New("staging replay worker receipt unavailable")
	}
	return nil
}

func runReplayWorkerReceipt(ctx context.Context, pool *pgxpool.Pool) {
	ticker := time.NewTicker(10 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
		heartbeat, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		err := refreshReplayWorkerReceipt(heartbeat, pool)
		cancel()
		if err != nil && ctx.Err() == nil {
			slog.Warn("staging replay worker receipt expired or unavailable")
		}
	}
}

// Separate from claim polling. A single bounded scanner visits each project
// via the existing commissioned discovery; PostgreSQL revalidates each scope.
func runFleetScheduledReplay(ctx context.Context, store postgresStore) {
	ticker := time.NewTicker(scheduledReplayPollInterval)
	defer ticker.Stop()
	var after string
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
		batch, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		projects, err := store.discoverCommissionedDeliveryProjects(batch, after, scheduledReplayBatchSize)
		if err != nil {
			cancel()
			if ctx.Err() == nil {
				slog.Warn("staging auto-replay discovery failed")
			}
			continue
		}
		for _, project := range projects {
			if batch.Err() != nil {
				break
			}
			err = store.runScheduledReplaySweep(batch, project, store.dueScheduledReplayDestinations)
			after = project
			if err != nil && ctx.Err() == nil {
				slog.Warn("staging auto-replay sweep failed", "project_id", project)
			}
		}
		if batch.Err() == nil && len(projects) < scheduledReplayBatchSize {
			after = ""
		}
		cancel()
	}
}

