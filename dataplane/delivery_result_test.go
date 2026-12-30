package main

import (
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
)

func TestDeliveryResultRollbackReclaimsSameEventAndAttempt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	id := seedDelivery(t, ctx, store, tenant)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}

	var receipts atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-secret", id, scope.destination)
		receipts.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: scope, url: receiver.URL, secret: []byte("fixture-secret")}, client: receiver.Client()}

	const reject = `
		ALTER TABLE hookstride_data.delivery_attempts
		ADD CONSTRAINT fixture_result_failure CHECK (false) NOT VALID`
	const restore = `
		ALTER TABLE hookstride_data.delivery_attempts DROP CONSTRAINT IF EXISTS fixture_result_failure`
	if _, err := pool.Exec(ctx, reject); err != nil {
		t.Fatal(err)
	}
	worked, attemptErr := worker.runOne(ctx)
	if _, err := pool.Exec(ctx, restore); err != nil {
		t.Fatal(err)
	}
	if attemptErr == nil || !worked || receipts.Load() != 1 {
		t.Fatalf("fixture did not fail the result write after receiver acknowledgement: %v", attemptErr)
	}

	var status string
	var completed, attempts int
	const inspect = `
		SELECT e.status, o.completed_attempts,
		       (SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=e.id)
		FROM hookstride_data.events e JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
		WHERE e.id=$1::uuid`
	if err := pool.QueryRow(ctx, inspect, id).Scan(&status, &completed, &attempts); err != nil ||
		status != "delivering" || completed != 0 || attempts != 0 {
		t.Fatalf("failed result unexpectedly changed attempt state: %s %d %d %v", status, completed, attempts, err)
	}

	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.delivery_outbox SET available_at = clock_timestamp() - interval '5 seconds'
		WHERE event_id = $1::uuid`, id); err != nil {
		t.Fatal(err)
	}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, id, 1, http.StatusNoContent, "delivered", "delivered")
	if receipts.Load() != 2 {
		t.Fatal("recovered send did not reach the receiver")
	}

	var dueWait, eventAge int64
	if err := pool.QueryRow(ctx, `
		SELECT due_wait_ms, event_age_ms FROM hookstride_data.delivery_attempts
		WHERE event_id = $1::uuid`, id).Scan(&dueWait, &eventAge); err != nil || dueWait < 5000 || eventAge < 0 {
		t.Fatalf("recovery wait was not recorded separately: due=%d age=%d %v", dueWait, eventAge, err)
	}
	// Validated durable acknowledgements remove outbox work.
	if worked, err := worker.runOne(ctx); err != nil || worked || receipts.Load() != 2 {
		t.Fatalf("completed event was dispatched again: %v", err)
	}
}
