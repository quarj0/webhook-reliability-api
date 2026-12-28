package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestVersionedNewProjectCommissionHTTPS(t *testing.T) {
	routerDSN := os.Getenv("HOOKSTRIDE_NEW_PROJECT_ROUTER_DSN")
	if routerDSN == "" {
		t.Skip("requires disposable same-database commissioning fixture")
	}
	outboundDSN := os.Getenv("HOOKSTRIDE_NEW_PROJECT_OUTBOUND_DSN")
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	pool := func(dsn, login string) *pgxpool.Pool {
		t.Helper()
		cfg, err := pgxpool.ParseConfig(dsn)
		if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
			cfg.ConnConfig.User != login || !strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci") ||
			os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
			t.Fatal("requires exact disposable runtime identity")
		}
		db, err := pgxpool.NewWithConfig(ctx, cfg)
		if err != nil {
			t.Fatal("restricted commissioning runtime unavailable")
		}
		t.Cleanup(db.Close)
		return db
	}
	router := pool(routerDSN, "event_plan_router_fixture")
	outbound := pool(outboundDSN, "event_plan_outbound_fixture")
	// No legacy implementation is available: a stale new-project route
	// must refuse rather than silently accept via a fallback metering path.
	mixed := mixedBillingIntake{
		versioned: eventPlanOutboundStore{postgresStore{db: outbound}},
		router:    postgresBillingRouteClassifier{db: router},
	}
	server := httptest.NewTLSServer((api{writes: mixed, publicV2API: true}).routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 5 * time.Second
	token, destination := os.Getenv("HOOKSTRIDE_NEW_PROJECT_TOKEN"), os.Getenv("HOOKSTRIDE_NEW_PROJECT_DESTINATION")
	if !strings.HasPrefix(token, "whrk_") || !uuidPattern.MatchString(destination) {
		t.Fatal("missing synthetic source configuration")
	}
	body := fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.new-project","payload":{"n":1}}`, destination)
	send := func() (int, []byte) {
		t.Helper()
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+"/api/v2/events/", bytes.NewBufferString(body))
		if err != nil {
			t.Fatal("invalid fixture request")
		}
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("Content-Type", "application/json")
		key := "fixture-new-project"
		if os.Getenv("HOOKSTRIDE_NEW_PROJECT_MODE") == "funded-flex" {
			key = "fixture-new-project-flex"
		}
		if os.Getenv("HOOKSTRIDE_NEW_PROJECT_MODE") == "funded-polling" {
			key = "fixture-new-project-polling"
		}
		if os.Getenv("HOOKSTRIDE_NEW_PROJECT_MODE") == "funded-residual" {
			key = "fixture-new-project-residual"
		}
		if os.Getenv("HOOKSTRIDE_NEW_PROJECT_MODE") == "blocked-after-refund" {
			key = "fixture-new-project-refunded"
		}
		req.Header.Set("Idempotency-Key", key)
		response, err := client.Do(req)
		if err != nil {
			t.Fatal("fixture route failed")
		}
		defer response.Body.Close()
		data, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
		if err != nil {
			t.Fatal("invalid fixture response")
		}
		return response.StatusCode, data
	}
	status, first := send()
	if os.Getenv("HOOKSTRIDE_NEW_PROJECT_MODE") == "blocked" ||
		os.Getenv("HOOKSTRIDE_NEW_PROJECT_MODE") == "blocked-after-refund" {
		if status != 503 {
			t.Fatalf("unpublished project expected 503 got %d", status)
		}
		return
	}
	if status != 201 {
		t.Fatalf("exact current roster expected 201 got %d", status)
	}
	status, duplicate := send()
	var a, b event
	if status != 200 || json.Unmarshal(first, &a) != nil || json.Unmarshal(duplicate, &b) != nil ||
		!uuidPattern.MatchString(a.ID) || a.ID != b.ID {
		t.Fatal("new project duplicate did not preserve the exact receipt")
	}
}
