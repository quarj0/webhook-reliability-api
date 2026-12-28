package main

import (
	"context"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestVersionedHoldWorkerRestrictedSweep(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_VERSIONED_HOLD_WORKER_TEST_DSN")
	if dsn == "" {
		t.Skip("requires isolated versioned hold worker PostgreSQL")
	}
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.User != "event_plan_hold_worker_fixture" ||
		!strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci") ||
		os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("requires exact disposable hold worker role")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	db, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal("isolated hold worker database unavailable")
	}
	defer db.Close()
	target := os.Getenv("HOOKSTRIDE_VERSIONED_HOLD_TARGET")
	expected := [3]int{}
	for i, key := range []string{
		"HOOKSTRIDE_VERSIONED_HOLD_RELEASED", "HOOKSTRIDE_VERSIONED_HOLD_EXPIRED", "HOOKSTRIDE_VERSIONED_HOLD_DEFERRED",
	} {
		expected[i], err = strconv.Atoi(os.Getenv(key))
		if err != nil || expected[i] < 0 || expected[i] > 100 {
			t.Fatal("invalid isolated sweep expectation")
		}
	}
	result, err := sweepVersionedHolds(ctx, db, target, strings.Repeat("b", 64), 50)
	if err != nil {
		t.Fatal(err)
	}
	if result.Released != expected[0] || result.Expired != expected[1] || result.Deferred != expected[2] {
		t.Fatalf("unexpected synthetic sweep result: %+v", result)
	}
}
