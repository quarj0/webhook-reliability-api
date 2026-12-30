package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"testing"
)

const crashFixturePath = "/tmp/hookstride-crash-fixture.json"
const crashReadyPath = "/tmp/hookstride-crash-ready"

type crashFixture struct {
	Project string
	Key string
	Destination string
	EventID string
}

func crashAcceptance(f crashFixture, key string) acceptance {
	payload := json.RawMessage(`{"fixture":true}`)
	return acceptance{Scope: f.Destination, Key: key, Fingerprint: sha256.Sum256(payload),
		Deliveries: []delivery{{Endpoint: f.Destination, Type: "fixture.crash", Payload: payload}}}
}

// The isolated Docker harness kills PostgreSQL after the uncommitted
// transaction signals readiness, then starts the same container and checks WAL
// recovery. Never run this against a customer database.
func TestPostgresCrashRecovery(t *testing.T) {
	phase := os.Getenv("HOOKSTRIDE_POSTGRES_CRASH_PHASE")
	if phase == "" {
		t.Skip("requires the isolated PostgreSQL crash harness")
	}
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	switch phase {
	case "prepare":
		tenant := seedTenant(t, ctx, pool, 5)
		f := crashFixture{Project: tenant.project, Key: tenant.key, Destination: tenant.endpoints[0]}
		key := sha256.Sum256([]byte(f.Key))
		accepted, duplicate, err := store.accept(ctx, key, crashAcceptance(f, "acked"))
		if err != nil || duplicate || len(accepted) != 1 {
			t.Fatalf("initial acceptance: %v", err)
		}
		f.EventID = accepted[0].ID
		raw, err := json.Marshal(f)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(crashFixturePath, raw, 0600); err != nil {
			t.Fatal(err)
		}
		// Leave a partially written transaction open, with no acknowledgement.
		tx, err := pool.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer tx.Rollback(ctx)
		input := crashAcceptance(f, "unacked")
		if _, err := reserveReceipt(ctx, tx, f.Project, input); err != nil {
			t.Fatal(err)
		}
		uncommitted, err := writeOutbox(ctx, tx, f.Project, input.Deliveries, input)
		if err != nil {
			t.Fatal(err)
		}
		if err := saveReceipt(ctx, tx, f.Project, input, uncommitted); err != nil {
			t.Fatal(err)
		}
		limit := int64(5)
		if err := chargeQuota(ctx, tx, f.Project, &limit, 1); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(crashReadyPath, []byte("ready"), 0600); err != nil {
			t.Fatal(err)
		}
		// The harness must kill the database/container while this transaction
		// is open. Returning normally would invalidate the crash test.
		<-ctx.Done()
		t.Fatal("crash harness did not interrupt the open transaction")
	case "verify":
		raw, err := os.ReadFile(crashFixturePath)
		if err != nil {
			t.Fatal(err)
		}
		var f crashFixture
		if err := json.Unmarshal(raw, &f); err != nil || !uuidPattern.MatchString(f.Project) || !uuidPattern.MatchString(f.EventID) {
			t.Fatalf("invalid crash fixture: %v", err)
		}
		assertCounts := func(want int) {
			t.Helper()
			var accepted, events, queued, receipts int
			err := pool.QueryRow(ctx, `
				SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
				       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
				       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
				       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)
			`, f.Project).Scan(&accepted, &events, &queued, &receipts)
			if err != nil || accepted != want || events != want || queued != want || receipts != want {
				t.Fatalf("recovery counts accepted=%d events=%d queued=%d receipts=%d want=%d err=%v", accepted, events, queued, receipts, want, err)
			}
		}
		assertCounts(1)
		key := sha256.Sum256([]byte(f.Key))
		recovered, duplicate, err := store.accept(ctx, key, crashAcceptance(f, "acked"))
		if err != nil || !duplicate || len(recovered) != 1 || recovered[0].ID != f.EventID {
			t.Fatalf("acknowledged event or receipt lost: %v", err)
		}
		assertCounts(1)
		created, duplicate, err := store.accept(ctx, key, crashAcceptance(f, "unacked"))
		if err != nil || duplicate || len(created) != 1 {
			t.Fatalf("unacknowledged work could not be retried: %v", err)
		}
		assertCounts(2)
		// Both recovered jobs must be deliverable, not simply present in a table.
		for range 2 {
			job, err := store.claimDelivery(ctx, destinationScope{f.Project, f.Destination}, deliveryLease)
			if err != nil || job == nil {
				t.Fatalf("recovered job claim: %v", err)
			}
			status := 204
			if ok, err := store.finishDelivery(ctx, *job, deliveryResult{outcome: "delivered", status: &status}); err != nil || !ok {
				t.Fatalf("recovered job completion: %v", err)
			}
		}
		var delivered, queued, attempts int
		err = pool.QueryRow(ctx, `
			SELECT (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid AND status='delivered'),
			       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
			       (SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid)
		`, f.Project).Scan(&delivered, &queued, &attempts)
		if err != nil || delivered != 2 || queued != 0 || attempts != 2 {
			t.Fatalf("recovered delivery counts: %d %d %d %v", delivered, queued, attempts, err)
		}
		t.Log("WAL recovery preserved acknowledged identity, rolled back uncommitted usage/outbox and recovered both delivery jobs")
	default:
		t.Fatal(fmt.Errorf("invalid crash phase %q", phase))
	}
}
