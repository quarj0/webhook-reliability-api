package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// Launched only by the disposable Django/Go paid-period PostgreSQL fixture.
// It exercises the actual Go worker with a restricted synthetic delivery login
// and a loopback receiver; no network/provider customer credentials.
func TestActualCustomDispatchWorkerFixture(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_TEST_DATABASE_URL")
	adminDSN := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_ADMIN_URL")
	if dsn == "" || adminDSN == "" {
		t.Skip("disposable paid Custom source and target fixture required")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	config, err := pgxpool.ParseConfig(dsn)
	if err != nil || config.ConnConfig.Host != "127.0.0.1" ||
		config.ConnConfig.Database != "test_hookstride_source_test" ||
		config.ConnConfig.User != "custom_dispatch_fixture_worker" {
		t.Fatal("invalid disposable worker scope")
	}
	adminConfig, err := pgxpool.ParseConfig(adminDSN)
	if err != nil || adminConfig.ConnConfig.Host != config.ConnConfig.Host ||
		adminConfig.ConnConfig.Port != config.ConnConfig.Port ||
		adminConfig.ConnConfig.Database != config.ConnConfig.Database {
		t.Fatal("invalid disposable owner scope")
	}
	admin, err := pgxpool.NewWithConfig(ctx, adminConfig)
	if err != nil {
		t.Fatal(err)
	}
	defer admin.Close()
	pool := newRuntimePool(ctx, config, 2, "1")
	defer pool.Close()
	store := postgresStore{pool}
	capability, err := store.customDispatchCapability(ctx)
	if err != nil || !capability {
		t.Fatalf("exact worker capability unavailable: %v", err)
	}
	project := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_PROJECT")
	destination := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_DESTINATION")
	workspace := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_WORKSPACE")
	if strings.TrimSpace(project) == "" || strings.TrimSpace(destination) == "" ||
		strings.TrimSpace(workspace) == "" {
		t.Fatal("missing exact synthetic scope")
	}
	counter := func() int64 {
		t.Helper()
		var value int64
		if err := admin.QueryRow(ctx, "SELECT consumed FROM hookstride_data.custom_period_grants WHERE workspace_id=$1::uuid", workspace).Scan(&value); err != nil {
			t.Fatal(err)
		}
		return value
	}
	before := counter()
	stopped := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_STOPPED") == "1"
	stoppedEvent := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_STOPPED_EVENT")
	if stoppedEvent == "" {
		t.Fatal("missing synthetic stopped-period funded event")
	}
	// Preserve one actual funded event for the later source-stop phase.
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.delivery_outbox SET available_at=clock_timestamp()+CASE WHEN $2::boolean THEN interval '0 seconds' ELSE interval '2 minutes' END WHERE event_id=$1::uuid AND lease_token IS NULL", stoppedEvent, stopped); err != nil {
		t.Fatal(err)
	}

	if !stopped {
		priorEvent := os.Getenv("HOOKSTRIDE_CUSTOM_WORKER_FIXTURE_PRIOR_EVENT")
		if !uuidPattern.MatchString(priorEvent) {
			t.Fatal("missing actual prior-plan funded event")
		}
		// Reserve real live leases through the actual restricted role. Each
		// actual SQL gate invocation is inside the same READ COMMITTED
		// transaction; no simulated marks or fake clocks.
		tx, err := pool.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer tx.Rollback(ctx)
		rows, err := tx.Query(ctx, `
			WITH selected AS (
			  SELECT event_id FROM hookstride_data.delivery_outbox
			  WHERE scope_project=$1::uuid AND scope_destination=$2::uuid
			    AND lease_token IS NULL AND available_at<=clock_timestamp()
			    ORDER BY (event_id=$3::uuid) DESC,event_id LIMIT 101
			), leased AS (
			  UPDATE hookstride_data.delivery_outbox o
			  SET lease_token=gen_random_uuid(),available_at=clock_timestamp()+interval '30 seconds'
			  FROM selected WHERE o.event_id=selected.event_id
			  RETURNING o.event_id,o.lease_token
			)
			SELECT event_id::text,lease_token::text FROM leased ORDER BY (event_id=$3::uuid) DESC,event_id
		`, project, destination, priorEvent)
		if err != nil {
			t.Fatal(err)
		}
		type lease struct{ event, token string }
		var leased []lease
		for rows.Next() {
			var item lease
			if err := rows.Scan(&item.event, &item.token); err != nil {
				rows.Close()
				t.Fatal(err)
			}
			leased = append(leased, item)
		}
		rows.Close()
		if rows.Err() != nil || len(leased) != 101 {
			t.Fatalf("expected 101 actual funded leases, got %d: %v", len(leased), rows.Err())
		}
		for _, item := range leased {
			if _, err := tx.Exec(ctx, "UPDATE hookstride_data.events SET status='delivering' WHERE id=$1::uuid", item.event); err != nil {
				t.Fatal(err)
			}
		}
		measurementStart := time.Now()
		for i, item := range leased {
			var status string
			err := tx.QueryRow(ctx, "SELECT hookstride_data.custom_dispatch_authorize($1::uuid,$2::uuid,$3::uuid,$4::uuid)", project, destination, item.event, item.token).Scan(&status)
			expected := "permitted"
			if i == 100 {
				expected = "rate_limited"
			}
			if err != nil || status != expected {
				t.Fatalf("rolling workspace cap at index %d: %q, %v", i, status, err)
			}
		}
		if time.Since(measurementStart) >= time.Second {
			t.Fatal("synthetic rolling window proof exceeded one second")
		}
		var status string
		if err := tx.QueryRow(ctx, "SELECT hookstride_data.custom_dispatch_authorize($1::uuid,$2::uuid,$3::uuid,$4::uuid)", project, destination, leased[0].event, leased[0].token).Scan(&status); err != nil || status != "already_reserved" {
			t.Fatalf("duplicate lease permitted again: %q, %v", status, err)
		}
		if err := tx.Commit(ctx); err != nil {
			t.Fatal(err)
		}
		var priorMarked bool
		if leased[0].event != priorEvent {
			t.Fatal("prior funded backlog was not included in the rolling proof")
		}
		if err := admin.QueryRow(ctx, "SELECT prior_delivery_event_id=event_id AND outbound_event_id IS NULL AND inbound_event_id IS NULL FROM hookstride_data.custom_dispatch_marks WHERE lease_token=$1::uuid", leased[0].token).Scan(&priorMarked); err != nil || !priorMarked {
			t.Fatalf("prior funded lease was not included in Custom cap: %v", err)
		}
		if _, err := admin.Exec(ctx, "DELETE FROM hookstride_data.custom_dispatch_marks WHERE lease_token=$1::uuid", leased[0].token); err == nil {
			t.Fatal("an active dispatch mark was removable")
		}
		// Explicit source project deactivation is distinct from commercial
		// exhaustion/stop. A stale still-active Go projection must not bypass it.
		if _, err := admin.Exec(ctx, "UPDATE public.webhooks_project SET is_active=false WHERE id=$1::uuid", project); err != nil {
			t.Fatal(err)
		}
		denied := pool.QueryRow(ctx, "SELECT hookstride_data.custom_dispatch_authorize($1::uuid,$2::uuid,$3::uuid,$4::uuid)", project, destination, leased[100].event, leased[100].token).Scan(&status)
		if _, err := admin.Exec(ctx, "UPDATE public.webhooks_project SET is_active=true WHERE id=$1::uuid", project); err != nil {
			t.Fatal(err)
		}
		if denied == nil {
			t.Fatal("inactive source project with stale active Go projection was permitted")
		}
		// The same authorized login may not use a different project or lease.
		if err := pool.QueryRow(ctx, "SELECT hookstride_data.custom_dispatch_authorize($1::uuid,$2::uuid,$3::uuid,$4::uuid)", "00000000-0000-4000-8000-000000000001", destination, leased[0].event, leased[0].token).Scan(&status); err == nil {
			t.Fatal("foreign project lease was accepted")
		}
	}

	var receives atomic.Int32
	receiver := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		receives.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer receiver.Close()
	worker := deliveryWorker{
		store: store,
		target: deliveryTarget{
			scope: destinationScope{project: project, destination: destination},
			url: receiver.URL, secret: []byte("synthetic-custom-dispatch-secret"),
		},
		client: receiver.Client(),
		commissioned: true,
		customRate: capability,
	}
	// Actual worker under workspace rate pressure defers without contacting
	// the receiver, and without manufacturing a failed delivery attempt.
	var deferredID string
	if err := admin.QueryRow(ctx, "SELECT event_id::text FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid AND scope_destination=$2::uuid AND available_at<=clock_timestamp() AND lease_token IS NULL ORDER BY available_at,event_id LIMIT 1", project, destination).Scan(&deferredID); err != nil {
		t.Fatal(err)
	}
	guard, err := admin.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer guard.Rollback(ctx)
	if _, err := guard.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", "hookstride-custom-dispatch:"+workspace); err != nil {
		t.Fatal(err)
	}
	if worked, err := worker.runOne(ctx); err != nil || !worked || receives.Load() != 0 {
		t.Fatalf("rate pressure did not defer actual worker: %v, %v, %d", worked, err, receives.Load())
	}
	if err := guard.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	var attemptCount int
	if err := admin.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=$1::uuid", deferredID).Scan(&attemptCount); err != nil || attemptCount != 0 {
		t.Fatalf("deferred event manufactured a receiver attempt: %d, %v", attemptCount, err)
	}
	time.Sleep(1200 * time.Millisecond)
	// The cumulative fixture includes real held releases, replay, and inbound
	// fanout. A deferred row goes to the tail behind the existing due work;
	// use that actual bounded backlog rather than an arbitrary twelve claims.
	var due int
	if err := admin.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.delivery_outbox
		WHERE scope_project=$1::uuid AND scope_destination=$2::uuid
		AND available_at<=clock_timestamp()`, project, destination).Scan(&due); err != nil || due < 1 || due > 256 {
		t.Fatalf("unexpected bounded fixture backlog: %d, %v", due, err)
	}
	var delivered, stoppedDelivered bool
	for range due + 1 {
		worked, err := worker.runOne(ctx)
		if err != nil || !worked {
			t.Fatalf("funded dispatch did not resume: %v, %v", worked, err)
		}
		if err := admin.QueryRow(ctx, "SELECT status='delivered' FROM hookstride_data.events WHERE id=$1::uuid", deferredID).Scan(&delivered); err != nil {
			t.Fatal(err)
		}
		if stopped {
			if err := admin.QueryRow(ctx, "SELECT status='delivered' FROM hookstride_data.events WHERE id=$1::uuid", stoppedEvent).Scan(&stoppedDelivered); err != nil {
				t.Fatal(err)
			}
		}
		if delivered && (!stopped || stoppedDelivered) {
			break
		}
	}
	if !delivered || receives.Load() == 0 {
		t.Fatal("the same deferred funded event did not reach its receiver")
	}
	if stopped && !stoppedDelivered {
		t.Fatal("source-stopped funded event did not deliver")
	}
	if counter() != before {
		t.Fatal("funded delivery/retry changed paid credit consumption")
	}
	// Retention still runs as the exact restricted worker using its scoped
	// definer; no direct owner table access in the worker.
	if _, _, err := pruneCommissionedHistory(ctx, pool, project); err != nil {
		t.Fatalf("commissioned Custom retention failed: %v", err)
	}
}
