package main

import (
	"context"
	"errors"
	"log"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// The hold service has its own execute-only physical database identity.
// Losing this service never blocks already-funded delivery; the intake SQL
// independently refuses new holds while its exact persisted lease is stale.
type commissionedVersionedHoldRuntime struct {
	db               *pgxpool.Pool
	target, manifest string
}

func openCommissionedVersionedHoldRuntime(ctx context.Context, base *pgxpool.Pool,
	dsn, target, manifest string,
) (*commissionedVersionedHoldRuntime, error) {
	if base == nil || dsn == "" || !uuidPattern.MatchString(target) || !validBillingManifest(manifest) {
		return nil, errors.New("versioned hold worker commissioning unavailable")
	}
	baseConfig := base.Config().ConnConfig
	candidate, err := pgxpool.ParseConfig(dsn)
	if err != nil || candidate.ConnConfig.User == baseConfig.User ||
		!sameBillingTLS(baseConfig, candidate.ConnConfig) {
		return nil, errors.New("versioned hold worker TLS identity unavailable")
	}
	expected, err := readBillingDatabaseIdentity(ctx, base)
	if err != nil || expected.target != target || !validBillingManifest(expected.systemDigest) {
		return nil, errors.New("versioned hold worker physical identity unavailable")
	}
	candidate.MaxConns = 1
	if candidate.ConnConfig.RuntimeParams == nil {
		candidate.ConnConfig.RuntimeParams = map[string]string{}
	}
	candidate.ConnConfig.RuntimeParams["synchronous_commit"] = "on"
	pinBillingPool(candidate, expected)
	db, err := pgxpool.NewWithConfig(ctx, candidate)
	if err != nil {
		return nil, errors.New("versioned hold worker connection unavailable")
	}
	var until time.Time
	now := time.Now()
	err = db.QueryRow(ctx, "SELECT hookstride_data.event_plan_hold_heartbeat($1::uuid,$2)",
		target, manifest).Scan(&until)
	if err != nil || !until.After(now) || until.After(time.Now().Add(120*time.Second)) {
		db.Close()
		return nil, errors.New("versioned hold worker exact authority unavailable")
	}
	return &commissionedVersionedHoldRuntime{db: db, target: target, manifest: manifest}, nil
}

func (r *commissionedVersionedHoldRuntime) sweep(ctx context.Context) (versionedHoldSweepResult, error) {
	return sweepVersionedHolds(ctx, r.db, r.target, r.manifest, 10)
}

// Do not run unbounded work or replay an uncertain operation in the same
// cycle. The next scan observes only genuinely still-held rows; the SQL
// atomically validates each receipt, exact source and current credit authority.
func runCommissionedVersionedHolds(ctx context.Context, base *pgxpool.Pool, dsn, target, manifest string) {
	ticker := time.NewTicker(5 * time.Second)
	defer ticker.Stop()
	var runtime *commissionedVersionedHoldRuntime
	defer func() {
		if runtime != nil {
			runtime.db.Close()
		}
	}()
	var lastWarning time.Time
	for ctx.Err() == nil {
		if runtime == nil {
			startup, cancel := context.WithTimeout(ctx, 5*time.Second)
			runtime, _ = openCommissionedVersionedHoldRuntime(startup, base, dsn, target, manifest)
			cancel()
		}
		if runtime != nil {
			cycle, cancel := context.WithTimeout(ctx, 20*time.Second)
			_, err := runtime.sweep(cycle)
			cancel()
			if err != nil {
				runtime.db.Close()
				runtime = nil
			}
		}
		if runtime == nil && ctx.Err() == nil && time.Since(lastWarning) >= time.Minute {
			log.Print("Versioned hold worker unavailable; existing funded delivery continues")
			lastWarning = time.Now()
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
