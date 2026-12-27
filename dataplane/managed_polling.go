package main

import (
	"context"
	"log"
	"os"
	"strings"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// The private login can be provisioned or rotated after ingress starts.
// Never substitute the ingress database owner for the lease authority.
type managedPollingStore struct {
	pool   atomic.Pointer[pgxpool.Pool]
	target string
}

func (s *managedPollingStore) ready(ctx context.Context) bool {
	pool := s.pool.Load()
	return pool != nil && pollingLeaseRuntimeReady(ctx, pool, s.target)
}
func (s *managedPollingStore) claimPollingLease(ctx context.Context, digest [32]byte, target pollingTarget, limit int) ([]leasedPollingEvent, error) {
	pool := s.pool.Load()
	if pool == nil {
		return nil, errPollingRuntimeUnavailable
	}
	return (pollingLeaseRuntimeStore{pool}).claimPollingLease(ctx, digest, target, limit)
}
func (s *managedPollingStore) acknowledgePollingLease(ctx context.Context, digest [32]byte, target pollingTarget, lease string, position int64) (int64, error) {
	pool := s.pool.Load()
	if pool == nil {
		return 0, errPollingRuntimeUnavailable
	}
	return (pollingLeaseRuntimeStore{pool}).acknowledgePollingLease(ctx, digest, target, lease, position)
}
func (s *managedPollingStore) replace(pool *pgxpool.Pool) {
	if old := s.pool.Swap(pool); old != nil {
		old.Close()
	}
}
func (s *managedPollingStore) run(ctx context.Context, path string) {
	defer s.replace(nil)
	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()
	current, state := "", ""
	for {
		raw, err := os.ReadFile(path)
		dsn := strings.TrimSpace(string(raw))
		next := "login unavailable"
		if err != nil || dsn == "" || dsn != current {
			s.replace(nil)
			current = ""
		}
		if err == nil && dsn != "" {
			check, cancel := context.WithTimeout(ctx, 3*time.Second)
			if current == "" {
				if pool, err := openPollingLeaseRuntimePool(check, dsn, s.target); err == nil {
					s.replace(pool)
					current = dsn
				}
			} else if !s.ready(check) {
				s.replace(nil)
				current = ""
			}
			cancel()
			next = "role or target unavailable"
			if current != "" {
				next = "ready"
			}
		}
		if state != next {
			log.Printf("polling lease authority: %s", next)
			state = next
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
