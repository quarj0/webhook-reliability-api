package main

import (
	"context"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestSharedProjectRateAcrossInstances(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	// Pin the fixture window across a possible minute boundary.
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.project_request_windows VALUES
		($1::uuid, date_trunc('minute', statement_timestamp())+interval '1 minute', 1)`, tenant.project); err != nil {
		t.Fatal(err)
	}
	var admitted atomic.Int32
	var group sync.WaitGroup
	for range 12 {
		group.Go(func() {
			ok, err := (postgresStore{pool}).takeProjectRequest(ctx, tenant.project, 5)
			if err != nil {
				t.Error(err)
			}
			if ok {
				admitted.Add(1)
			}
		})
	}
	group.Wait()
	if admitted.Load() != 4 {
		t.Fatalf("admitted %d, expected 4 additional requests", admitted.Load())
	}
	if ok, err := (postgresStore{pool}).takeProjectRequest(ctx, other.project, 5); err != nil || !ok {
		t.Fatalf("other tenant blocked: %v", err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.project_request_windows SET window_start=statement_timestamp()-interval '2 minutes' WHERE project_id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	if ok, err := (postgresStore{pool}).takeProjectRequest(ctx, tenant.project, 5); err != nil || !ok {
		t.Fatalf("new window did not reset: %v", err)
	}
}

func TestFairWriterAlternatesWaitingProjectsAndCancels(t *testing.T) {
	f := &fairWriter{capacity: 1, maxWaiting: 4}
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	held := f.acquire(ctx, "noisy")
	if held == nil {
		t.Fatal("initial admission failed")
	}
	defer held()
	order := make(chan string, 3)
	queue := func(project string, want int) {
		t.Helper()
		go func() {
			release := f.acquire(ctx, project)
			if release == nil {
				order <- "cancelled"
				return
			}
			order <- project
			release()
		}()
		for {
			f.mu.Lock()
			n := len(f.waiting)
			f.mu.Unlock()
			if n == want {
				return
			}
			select {
			case <-ctx.Done():
				t.Fatal("request did not enter queue")
			case <-time.After(time.Millisecond):
			}
		}
	}
	queue("noisy", 1)
	queue("noisy", 2)
	queue("quiet", 3)
	cancelled, stop := context.WithCancel(ctx)
	stop()
	if f.acquire(cancelled, "cancelled") != nil {
		t.Fatal("cancelled request admitted")
	}
	held()
	for _, want := range []string{"quiet", "noisy", "noisy"} {
		select {
		case got := <-order:
			if got != want {
				t.Fatalf("got %s want %s", got, want)
			}
		case <-ctx.Done():
			t.Fatal("scheduler stalled")
		}
	}
}

func TestDestinationPermitLimitsAndRecovery(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	other := seedTenant(t, ctx, pool, 20)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	var jobs []*deliveryJob
	for range 4 {
		seedDelivery(t, ctx, s, tenant)
	}
	for range 3 {
		job, err := s.claimDelivery(ctx, scope, deliveryLease)
		if err != nil || job == nil {
			t.Fatalf("claim: %v", err)
		}
		jobs = append(jobs, job)
	}
	var group sync.WaitGroup
	var allowed atomic.Int32
	for _, job := range jobs {
		group.Go(func() {
			ok, err := s.acquireDestinationPermit(ctx, tenant.project, *job)
			if err != nil {
				t.Error(err)
			}
			if ok {
				allowed.Add(1)
			}
		})
	}
	group.Wait()
	if allowed.Load() != 2 {
		t.Fatalf("allowed %d concurrent deliveries", allowed.Load())
	}
	if job, err := s.claimDeliveryWithLimits(ctx, scope, deliveryLease, false, true); err != nil || job != nil {
		t.Fatalf("saturated destination was not skipped: %v", err)
	}
	seedDelivery(t, ctx, s, other)
	foreign, err := s.claimDeliveryWithLimits(ctx, destinationScope{other.project, other.endpoints[0]}, deliveryLease, false, true)
	if err != nil || foreign == nil {
		t.Fatalf("other destination blocked: %v", err)
	}
	if ok, err := s.acquireDestinationPermit(ctx, other.project, *foreign); err != nil || !ok {
		t.Fatalf("other destination permit: %v", err)
	}
	var token string
	if err := pool.QueryRow(ctx, "SELECT lease_token::text FROM hookstride_data.destination_permits WHERE project_id=$1 LIMIT 1", tenant.project).Scan(&token); err != nil {
		t.Fatal(err)
	}
	for _, job := range jobs {
		if job.lease == token {
			if ok, err := s.finishDelivery(ctx, *job, deliveryResult{outcome:"deferred", retryDelay:time.Hour, destinationPermit:true}); err != nil || !ok {
				t.Fatalf("permit release: %v", err)
			}
		}
	}
	job, err := s.claimDeliveryWithLimits(ctx, scope, deliveryLease, false, true)
	if err != nil || job == nil {
		t.Fatalf("released destination still blocked: %v", err)
	}
	if ok, err := s.acquireDestinationPermit(ctx, tenant.project, *job); err != nil || !ok {
		t.Fatalf("replacement permit: %v", err)
	}
	// Simulate lease expiry; a future claimant must recover capacity.
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destination_permits SET expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	for _, old := range jobs {
		if old.lease != token {
			// Only still-owned jobs may acquire, and expired permits are cleaned.
			if ok, err := s.acquireDestinationPermit(ctx, tenant.project, *old); err != nil || !ok {
				t.Fatalf("expired permit recovery: %v", err)
			}
			break
		}
	}
}
