package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
)

const fleetPageSize = 128

// A pinned database binding selects commissioned ownership automatically.
// Until the target is provisioned, an explicit pilot can continue serving
// its own scope. An unbound worker never treats an empty list as all tenants.
func fleetDeliveryMode(target, pilot, list string) (bool, error) {
	if target == "" {
		return false, nil
	}
	if !uuidPattern.MatchString(target) || target == "00000000-0000-0000-0000-000000000000" {
		return false, errors.New("invalid fleet database identity")
	}
	if pilot != "" || list != "" {
		return false, errors.New("fleet authority cannot be combined with explicit project selection")
	}
	return true, nil
}

// A bounded page, shared by all delivery slots. A poll may advance only once
// every project in the page has been offered a slot. No per-tenant goroutines.
type fleetPageSchedule struct {
	mu         sync.Mutex
	workers    []deliveryWorker
	ready      []bool
	cursor     int
	visited    int
	generation uint64
}

func (s *fleetPageSchedule) pageVisited() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.visited >= len(s.workers)
}

func (s *fleetPageSchedule) replace(workers []deliveryWorker) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.generation++
	s.workers = workers
	s.ready = make([]bool, len(workers))
	for i := range s.ready {
		s.ready[i] = true
	}
	s.cursor, s.visited = 0, 0
}

func (s *fleetPageSchedule) next() (deliveryWorker, int, uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for range s.workers {
		i := s.cursor
		s.cursor = (s.cursor + 1) % len(s.workers)
		if s.visited < len(s.workers) {
			s.visited++
		}
		if s.ready[i] {
			return s.workers[i], i, s.generation
		}
	}
	return deliveryWorker{}, -1, s.generation
}

func (s *fleetPageSchedule) unavailable(index int, generation uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if generation == s.generation && index >= 0 && index < len(s.ready) {
		s.ready[index] = false
	}
}

func (s *fleetPageSchedule) runNext(ctx context.Context) (bool, error) {
	worker, i, generation := s.next()
	if i < 0 {
		return false, nil
	}
	worked, err := worker.runOne(ctx)
	if !worked || err != nil {
		s.unavailable(i, generation)
	}
	return true, err
}

func (s *fleetPageSchedule) poll(ctx context.Context, worker deliveryWorker, key []byte) {
	var after string
	timer := time.NewTimer(0)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
		}
		if !s.pageVisited() {
			timer.Reset(deliveryPollInterval)
			continue
		}
		pollCtx, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		projects, err := worker.store.discoverDeliveryPage(pollCtx, after, fleetPageSize, true)
		cancel()
		if err != nil {
			s.replace(nil) // Never continue scheduling a stale page after a failed refresh.
			if ctx.Err() == nil {
				slog.Warn("commissioned delivery discovery failed")
			}
			timer.Reset(time.Second)
			continue
		}
		workers := make([]deliveryWorker, 0, len(projects))
		for _, project := range projects {
			resolver, err := newProjectDeliveryResolver(project, key)
			if err != nil {
				slog.Error("commissioned delivery resolver unavailable")
				s.replace(nil)
				return
			}
			scoped := worker
			scoped.target.scope.project = project
			scoped.resolveTarget = resolver
			workers = append(workers, scoped)
		}
		s.replace(workers)
		if len(projects) == fleetPageSize {
			after = projects[len(projects)-1]
		} else {
			after = ""
		}
		timer.Reset(deliveryPollInterval)
	}
}

func fairFleetReady(ctx context.Context, store postgresStore, target string) bool {
	if !uuidPattern.MatchString(target) {
		return false
	}
	check, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
	defer cancel()
	var ready bool
	return store.db.QueryRow(check, "SELECT hookstride_data.fair_delivery_scheduler_ready($1::uuid)", target).
		Scan(&ready) == nil && ready
}

func runFairFleetClaim(ctx context.Context, worker deliveryWorker, key []byte, target string) (bool, error) {
	// Concurrent slots can observe a job disappearing between the advisory
	// offer and the real claim. Try a few other scopes before the normal poll.
	for range 4 {
		queryCtx, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		var scope destinationScope
		var recovery bool
		err := worker.store.db.QueryRow(queryCtx, `
			SELECT project_id::text,destination_id::text,prefer_recovery
			FROM hookstride_data.next_fair_delivery_scope($1::uuid,$2)
		`, target, worker.circuit).Scan(&scope.project, &scope.destination, &recovery)
		cancel()
		if errors.Is(err, pgx.ErrNoRows) {
			return false, nil
		}
		if err != nil {
			return false, err
		}
		resolver, err := newProjectDeliveryResolver(scope.project, key)
		if err != nil {
			return false, err
		}
		scoped := worker
		scoped.target.scope, scoped.resolveTarget = scope, resolver
		scoped.fairRecoveryPreference = &recovery
		if worked, err := scoped.runOne(ctx); worked || err != nil {
			return worked, err
		}
	}
	return false, nil
}

func runCommissionedFleet(ctx context.Context, worker deliveryWorker, key []byte, parallelism int) {
	scheduler := &fleetPageSchedule{}
	pollCtx, cancel := context.WithCancel(ctx)
	var background sync.WaitGroup
	claim := scheduler.runNext
	target := os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID")
	if fairFleetReady(ctx, worker.store, target) {
		claim = func(ctx context.Context) (bool, error) { return runFairFleetClaim(ctx, worker, key, target) }
	} else {
		// Migration-safe compatibility; no new scheduler grant is assumed.
		background.Go(func() { scheduler.poll(pollCtx, worker, key) })
	}
	background.Go(func() { runFleetRetention(pollCtx, worker.store) })
	if worker.commissionedReplay {
		background.Go(func() { runFleetScheduledReplay(pollCtx, worker.store) })
		background.Go(func() { runReplayWorkerReceipt(pollCtx, worker.store.db) })
	}
	worker.runClaims(ctx, parallelism, claim)
	cancel()
	background.Wait()
}

// Retention discovers all commissioned projects separately from due delivery
// work. A page never creates a persistent in-memory tenant registry.
func runFleetRetention(ctx context.Context, store postgresStore) {
	timer := time.NewTimer(time.Minute)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
		}
		after := ""
		for ctx.Err() == nil {
			sweepCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
			projects, err := store.discoverCommissionedDeliveryProjects(sweepCtx, after, fleetPageSize)
			cancel()
			if err != nil {
				slog.Warn("commissioned retention discovery failed")
				break
			}
			for _, project := range projects {
				if ctx.Err() != nil {
					return
				}
				sweepCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
				_, _, err := pruneCommissionedHistory(sweepCtx, store.db, project)
				cancel()
				if err != nil {
					slog.Warn("commissioned retention failed", "project_id", project)
				}
			}
			if len(projects) < fleetPageSize {
				break
			}
			after = projects[len(projects)-1]
		}
		timer.Reset(historyPruneInterval)
	}
}
