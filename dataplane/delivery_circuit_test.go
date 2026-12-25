package main

import "testing"

func TestDestinationCircuitSharedStateAndFencing(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	scope := destinationScope{owner.project, owner.endpoints[0]}
	code := 503
	for range circuitFailureThreshold {
		seedDelivery(t, ctx, store, owner)
		job, err := store.claimDeliveryWithCircuit(ctx, scope, deliveryLease, true)
		if err != nil || job == nil {
			t.Fatalf("claim: %v", err)
		}
		permit, err := store.acquireCircuit(ctx, owner.project, *job)
		if err != nil || permit == nil {
			t.Fatalf("permit: %v", err)
		}
		if ok, err := store.finishDelivery(ctx, *job, deliveryResult{
			status: &code, outcome: "failed", failureType: "receiver_http", circuit: permit,
		}); err != nil || !ok {
			t.Fatalf("finish: %v", err)
		}
	}
	id := seedDelivery(t, ctx, store, owner)
	if job, err := store.claimDeliveryWithCircuit(ctx, scope, deliveryLease, true); err != nil || job != nil {
		t.Fatalf("open circuit did not skip pending work: %v", err)
	}
	foreign := seedDelivery(t, ctx, store, other)
	job, err := store.claimDeliveryWithCircuit(ctx, destinationScope{other.project, other.endpoints[0]}, deliveryLease, true)
	if err != nil || job == nil || job.id != foreign {
		t.Fatalf("unrelated destination blocked: %v", err)
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.destination_circuits SET open_until=clock_timestamp()-interval '1 second'
		WHERE project_id=$1::uuid AND destination_id=$2::uuid`, owner.project, scope.destination); err != nil {
		t.Fatal(err)
	}
	job, err = store.claimDeliveryWithCircuit(ctx, scope, deliveryLease, true)
	if err != nil || job == nil || job.id != id || job.attempt != 1 {
		t.Fatalf("pending job lost or retry consumed: %v", err)
	}
	probe, err := store.acquireCircuit(ctx, owner.project, *job)
	if err != nil || probe == nil || probe.probe == "" {
		t.Fatalf("half-open probe not acquired: %v", err)
	}
	if second, err := store.acquireCircuit(ctx, owner.project, *job); err != nil || second != nil {
		t.Fatalf("second worker acquired the probe: %v", err)
	}
	seedDelivery(t, ctx, store, owner)
	if next, err := store.claimDeliveryWithCircuit(ctx, scope, deliveryLease, true); err != nil || next != nil {
		t.Fatalf("half-open claim bypassed the probe: %v", err)
	}
	success := 204
	if ok, err := store.finishDelivery(ctx, *job, deliveryResult{
		status: &success, outcome: "delivered", circuit: probe,
	}); err != nil || !ok {
		t.Fatalf("probe finish: %v", err)
	}
	if next, err := store.claimDeliveryWithCircuit(ctx, scope, deliveryLease, true); err != nil || next == nil {
		t.Fatalf("circuit did not recover: %v", err)
	}
	// A completion from a previous circuit generation cannot reopen it.
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	stale := &circuitPermit{project: owner.project, destination: scope.destination, generation: 0}
	for range circuitFailureThreshold {
		if err := recordCircuitResult(ctx, tx, stale, deliveryResult{status: &code, outcome: "retry"}); err != nil {
			t.Fatal(err)
		}
	}
	var failures int
	var open bool
	if err := tx.QueryRow(ctx, `
		SELECT failures, open_until IS NOT NULL FROM hookstride_data.destination_circuits
		WHERE project_id=$1::uuid AND destination_id=$2::uuid`, owner.project, scope.destination).Scan(&failures, &open); err != nil || open || failures != 0 {
		t.Fatalf("stale result affected recovered circuit: %v", err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
}

func TestDestinationCircuitSignals(t *testing.T) {
	for _, item := range []struct {
		status int
		outcome, failure string
		want int
	}{
		{503, "retry", "receiver_http", -1},
		{429, "retry", "receiver_http", -1},
		{404, "failed", "receiver_http", 1},
		{204, "delivered", "", 1},
		{0, "retry", "transport_or_unknown", -1},
		{0, "deferred", "proxy_unavailable", 0},
		{0, "failed", "network_policy", 0},
	} {
		result := deliveryResult{outcome: item.outcome, failureType: item.failure}
		if item.status != 0 {
			result.status = &item.status
		}
		if got := circuitSignal(result); got != item.want {
			t.Fatalf("signal for %+v = %d", item, got)
		}
	}
}
