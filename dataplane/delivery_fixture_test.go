package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"net/url"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func deliveryTestDatabase(t *testing.T) (context.Context, *pgxpool.Pool) {
	t.Helper()
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("set HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL to run PostgreSQL delivery tests")
	}
	parsed, err := url.Parse(dsn)
	if err != nil || parsed.Hostname() != "127.0.0.1" || parsed.Path != "/hookstride_data_plane_test" {
		t.Fatal("delivery testing requires a disposable loopback database named hookstride_data_plane_test")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	t.Cleanup(cancel)
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	return ctx, pool
}

func seedDelivery(t *testing.T, ctx context.Context, store postgresStore, tenant testTenant) string {
	t.Helper()
	key := sha256.Sum256([]byte(tenant.key))
	events, _, err := store.accept(ctx, key, acceptance{Deliveries: []delivery{
		{tenant.endpoints[0], "booking.confirmed", json.RawMessage(`{"sequence":1}`)},
	}})
	if err != nil || len(events) != 1 {
		t.Fatalf("fixture intake failed: %v", err)
	}
	return events[0].ID
}

func runClaim(t *testing.T, ctx context.Context, w deliveryWorker, want bool) {
	t.Helper()
	if worked, err := w.runOne(ctx); worked != want || err != nil {
		t.Fatalf("worker processed job=%v, want %v: %v", worked, want, err)
	}
}

func makeDue(t *testing.T, ctx context.Context, pool *pgxpool.Pool, id string) {
	t.Helper()
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.delivery_outbox SET available_at=clock_timestamp() WHERE event_id=$1::uuid`, id); err != nil {
		t.Fatal(err)
	}
}

func waitForStatus(t *testing.T, ctx context.Context, pool *pgxpool.Pool, id, wanted string) {
	t.Helper()
	ticker := time.NewTicker(10 * time.Millisecond)
	defer ticker.Stop()
	for {
		var status string
		if err := pool.QueryRow(ctx, "SELECT status FROM hookstride_data.events WHERE id=$1::uuid", id).Scan(&status); err != nil {
			t.Fatal(err)
		}
		if status == wanted {
			return
		}
		select {
		case <-ctx.Done():
			t.Fatalf("event status is %q, want %q", status, wanted)
		case <-ticker.C:
		}
	}
}

func checkAttempt(t *testing.T, ctx context.Context, pool *pgxpool.Pool, id string, attempt, code int, wantOutcome, wantState string) {
	t.Helper()
	var status int
	var internal, receiver int64
	var outcome, state string
	err := pool.QueryRow(ctx, `
		SELECT a.http_status, a.outcome, e.status, a.internal_pre_dispatch_us, a.receiver_response_us
		FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id
		WHERE a.event_id=$1::uuid AND a.attempt_number=$2`, id, attempt).Scan(&status, &outcome, &state, &internal, &receiver)
	if err != nil || status != code || outcome != wantOutcome || state != wantState || internal <= 0 || receiver <= 0 {
		t.Fatalf("attempt %d: HTTP %d outcome %q event %q internal=%dµs receiver=%dµs: %v",
			attempt, status, outcome, state, internal, receiver, err)
	}
}
