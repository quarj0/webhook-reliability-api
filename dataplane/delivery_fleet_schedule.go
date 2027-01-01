package main

import (
	"context"
	"errors"
	"log/slog"
	"sync"
	"time"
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
	wake       *deliveryWakeups
	mu         sync.Mutex
	workers    []deliveryWorker
	ready      []bool
	lastWake   []time.Time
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
	s.lastWake = make([]time.Time, len(workers))
	s.ready = make([]bool, len(workers))
	for i := range s.ready {
		s.ready[i] = true
	}
	s.cursor, s.visited = 0, 0
	// Discovery and idle claims run on independent timers. Wake sleeping slots
	// immediately, while keeping scoped database claims authoritative.
	if len(workers) > 0 && s.wake != nil {
		s.wake.signal()
	}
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

func (s *fleetPageSchedule) unavailable(index int, generation uint64, started ...time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if generation == s.generation && index >= 0 && index < len(s.ready) {
		if len(started) != 0 && s.lastWake[index].After(started[0]) {
			return // An older empty claim cannot consume a newer wakeup.
		}
		s.ready[index] = false
	}
}

func (s *fleetPageSchedule) runNext(ctx context.Context) (bool, error) {
	worker, i, generation := s.next()
	if i < 0 {
		return false, nil
	}
	started := time.Now()
	worker.wakePaced = func(delay time.Duration) {
		if delay < deliveryPollInterval {
			time.AfterFunc(delay, func() { s.pacedReady(i, generation) })
		}
	}
	worked, err := worker.runOne(ctx)
	if !worked || err != nil {
		s.unavailable(i, generation, started)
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

func runCommissionedFleet(ctx context.Context, worker deliveryWorker, key []byte, parallelism int) {
	scheduler := &fleetPageSchedule{wake: newDeliveryWakeups()}
	pollCtx, cancel := context.WithCancel(ctx)
	var background sync.WaitGroup
	background.Go(func() { scheduler.poll(pollCtx, worker, key) })
	background.Go(func() { runFleetRetention(pollCtx, worker.store) })
	worker.runClaimsWithWakeups(ctx, parallelism, scheduler.runNext, scheduler.wake)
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

// A reservation can hide a backlog from every parallel slot. Recheck only
// the original page and project. The database still decides eligibility.
func (s *fleetPageSchedule) pacedReady(i int, generation uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.generation != generation || i < 0 || i >= len(s.ready) {
		return
	}
	s.lastWake[i] = time.Now()
	s.ready[i] = true
	if s.wake != nil {
		s.wake.signal()
	}
}
