package main

import (
	"context"
	"encoding/hex"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestActualVersionedRecoveryWorker(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_WORKER_DSN")
	if dsn == "" {
		t.Skip("requires disposable versioned recovery role")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 25*time.Second)
	defer cancel()
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.User != "versioned_replay_worker_fixture" ||
		!strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci") ||
		os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("requires exact disposable TLS recovery worker")
	}
	db := newRuntimePool(ctx, cfg, 2, "1")
	defer db.Close()
	enabled, err := commissionedReplayMode(ctx, db, "", true)
	if err != nil || !enabled || refreshReplayWorkerReceipt(ctx, db) != nil {
		t.Fatal("automatic exact commissioned replay worker unavailable")
	}
	mode := os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_WORKER_MODE")
	if mode == "heartbeat" {
		return
	}
	project, destination := os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_PROJECT"), os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_DESTINATION")
	if !uuidPattern.MatchString(project) || !uuidPattern.MatchString(destination) {
		t.Fatal("missing exact disposable scope")
	}
	policy, err := hex.DecodeString(os.Getenv("HOOKSTRIDE_VERSIONED_REPLAY_POLICY"))
	if err != nil || len(policy) == 0 {
		t.Fatal("missing exact synthetic policy")
	}
	var receives atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		receives.Add(1)
		if mode == "fail" {
			w.WriteHeader(500)
			return
		}
		w.WriteHeader(200)
	}))
	defer receiver.Close()
	worker := deliveryWorker{
		store: postgresStore{db}, target: deliveryTarget{scope: destinationScope{project: project}},
		client: receiver.Client(), commissioned: true, commissionedReplay: true,
		resolveTarget: func(job deliveryJob) (deliveryTarget, error) {
			if job.destination != destination || len(job.config) == 0 {
				t.Fatal("worker claimed a different configured destination")
			}
			return deliveryTarget{
				scope: destinationScope{project: project, destination: destination},
				url: receiver.URL, secret: []byte("synthetic-versioned-replay-receiver"),
				autoReplayPolicy: policy,
			}, nil
		},
	}
	if done, err := worker.runOne(ctx); err != nil || !done {
		t.Fatalf("actual versioned recovery worker did not claim: %v, %v", done, err)
	}
	expected := int32(1)
	if mode == "stopped" {
		expected = 0
	}
	if receives.Load() != expected {
		t.Fatalf("actual receiver requests=%d, expected=%d", receives.Load(), expected)
	}
}
