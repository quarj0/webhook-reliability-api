package main

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
)

const maxManagedDeliveryProjects = 200

func managedDeliveryProjects(single, list string) ([]string, error) {
	if list == "" {
		list = single
	}
	projects := strings.Split(strings.ToLower(list), ",")
	if len(projects) > maxManagedDeliveryProjects {
		return nil, errors.New("too many managed delivery projects")
	}
	seen := make(map[string]bool, len(projects))
	for i, project := range projects {
		project = strings.TrimSpace(project)
		if !uuidPattern.MatchString(project) || seen[project] {
			return nil, errors.New("managed delivery projects must be unique UUIDs")
		}
		seen[project] = true
		projects[i] = project
	}
	return projects, nil
}

// A single readiness poll and one shared worker pool serve the configured
// projects. Claiming still checks paused destinations, ciphertext expiry,
// circuit state and every existing PostgreSQL lease/permit invariant.
type deliverySchedule struct {
	workers []deliveryWorker
	ready   []bool
	mu      sync.Mutex
	cursor  int
	epoch   uint64
}

func (s *deliverySchedule) replaceReady(ready map[string]bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.epoch++
	for i, worker := range s.workers {
		s.ready[i] = ready[worker.target.scope.project]
	}
}

func (s *deliverySchedule) next() (int, uint64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for range s.workers {
		i := s.cursor
		s.cursor = (s.cursor + 1) % len(s.workers)
		if s.ready[i] {
			return i, s.epoch
		}
	}
	return -1, s.epoch
}

func (s *deliverySchedule) runNext(ctx context.Context) (bool, error) {
	i, epoch := s.next()
	if i < 0 {
		return false, nil
	}
	worked, err := s.workers[i].runOne(ctx)
	if !worked || err != nil {
		s.mu.Lock()
		// A delayed claim result cannot invalidate a newer readiness poll.
		if epoch == s.epoch {
			s.ready[i] = false
		}
		s.mu.Unlock()
	}
	// A completed probe should let this slot move to the next ready
	// project immediately, even when a paused or leased destination
	// meant this particular project had nothing claimable.
	return true, err
}

func (s postgresStore) readyDeliveryProjects(ctx context.Context, projects []string) (map[string]bool, error) {
	rows, err := s.db.Query(ctx, `
		SELECT p.id::text FROM hookstride_data.projects p
		WHERE p.id = ANY($1::text[]::uuid[]) AND p.active
		  AND p.config_expires_at > statement_timestamp()
		  AND EXISTS (
		    SELECT 1 FROM hookstride_data.delivery_outbox o
		    WHERE o.scope_project = p.id AND o.available_at <= statement_timestamp()
		  )`, projects)
	if err != nil {
		return nil, err
	}
	ids, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	ready := make(map[string]bool, len(ids))
	for _, id := range ids {
		ready[id] = true
	}
	return ready, nil
}

func (s *deliverySchedule) poll(ctx context.Context, projects []string) {
	store := s.workers[0].store
	timer := time.NewTimer(0)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
		}
		pollCtx, cancel := context.WithTimeout(ctx, deliveryDBTimeout)
		ready, err := store.readyDeliveryProjects(pollCtx, projects)
		cancel()
		if err != nil {
			if ctx.Err() == nil {
				slog.Warn("managed delivery readiness poll failed")
			}
			timer.Reset(time.Second)
			continue
		}
		s.replaceReady(ready)
		timer.Reset(deliveryPollInterval)
	}
}
