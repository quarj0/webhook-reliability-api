package main

import (
	"context"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestProjectTokenBucketSharedBurstAndRefill(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	const spacing = time.Minute
	const burst = 4
	var group sync.WaitGroup
	var accepted atomic.Int32
	for range 16 {
		group.Go(func() {
			ok, err := s.takeProjectToken(ctx, tenant.project, spacing, burst)
			if err != nil {
				t.Error(err)
			}
			if ok {
				accepted.Add(1)
			}
		})
	}
	group.Wait()
	if accepted.Load() != burst {
		t.Fatalf("shared bucket accepted %d, want %d", accepted.Load(), burst)
	}
	if ok, err := s.takeProjectToken(ctx, other.project, spacing, burst); err != nil || !ok {
		t.Fatalf("separate project blocked: %v", err)
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.project_request_buckets
		SET next_at=statement_timestamp()+interval '2 minutes 30 seconds'
		WHERE project_id=$1::uuid`, tenant.project); err != nil {
		t.Fatal(err)
	}
	if ok, err := s.takeProjectToken(ctx, tenant.project, spacing, burst); err != nil || !ok {
		t.Fatalf("refilled token denied: %v", err)
	}
	if ok, err := s.takeProjectToken(ctx, tenant.project, spacing, burst); err != nil || ok {
		t.Fatalf("extra token admitted: %v", err)
	}
	if ok, err := s.takeProjectToken(ctx, tenant.project, 0, burst); err == nil || ok {
		t.Fatal("invalid spacing accepted")
	}
}

func TestFairWriterThreeProjectsNoStarvation(t *testing.T) {
	f := &fairWriter{capacity: 1, maxWaiting: 16}
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	hold := f.acquire(ctx, "a")
	if hold == nil {
		t.Fatal("initial slot unavailable")
	}
	defer hold()
	order := make(chan string, 7)
	var group sync.WaitGroup
	for i, project := range []string{"a", "a", "a", "b", "b", "b", "c"} {
		group.Go(func() {
			release := f.acquire(ctx, project)
			if release == nil {
				order <- "cancelled"
				return
			}
			order <- project
			release()
		})
		for {
			f.mu.Lock()
			n := len(f.waiting)
			f.mu.Unlock()
			if n == i+1 {
				break
			}
			select {
			case <-ctx.Done():
				t.Fatal("failed to queue fixture")
			case <-time.After(time.Millisecond):
			}
		}
	}
	hold()
	group.Wait()
	for _, want := range []string{"b", "c", "a", "b", "a", "b", "a"} {
		select {
		case got := <-order:
			if got != want {
				t.Fatalf("got %s want %s", got, want)
			}
		default:
			t.Fatal("missing admission")
		}
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.active != 0 || len(f.projects) != 0 || len(f.waiting) != 0 {
		t.Fatal("scheduler leaked inactive project state")
	}
}

func TestDestinationCircuitRejectsExpiredAndSupersededLease(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 5)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	id := seedDelivery(t, ctx, s, tenant)
	job, err := s.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	makeDue(t, ctx, pool, id)
	if permit, err := s.acquireCircuit(ctx, tenant.project, *job); err != nil || permit != nil {
		t.Fatalf("expired job acquired circuit: %v", err)
	}
	replacement, err := s.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || replacement == nil || replacement.lease == job.lease {
		t.Fatalf("lease recovery: %v", err)
	}
	if permit, err := s.acquireCircuit(ctx, tenant.project, *job); err != nil || permit != nil {
		t.Fatalf("superseded worker acquired circuit: %v", err)
	}
	if permit, err := s.acquireCircuit(ctx, tenant.project, *replacement); err != nil || permit == nil {
		t.Fatalf("valid replacement blocked: %v", err)
	}
}
