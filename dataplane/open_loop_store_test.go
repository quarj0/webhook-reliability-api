package main

import (
	"context"
	"errors"
	"sync"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"
)

// Record bounded categories only. The fixture still returns the original
// errors to the HTTP layer, including any ambiguous acknowledgement.
type openLoopStore struct {
	ingressStore
	mu       sync.Mutex
	failures map[string]int
}

func (s *openLoopStore) record(stage string, err error) {
	if err == nil {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.failures == nil {
		s.failures = make(map[string]int)
	}
	kind := openLoopFailureKind(err)
	if kind == "other_transport_error" {
		kind = "other_store_error"
	}
	s.failures[stage+"/"+kind]++
}

func (s *openLoopStore) accept(ctx context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	events, duplicate, err := s.ingressStore.accept(ctx, key, input)
	s.record("persist", err)
	return events, duplicate, err
}

func (s *openLoopStore) observe(a *projectAdmission) {
	resolve, rate := a.resolve, a.rate
	a.resolve = func(ctx context.Context, key [32]byte, scope string) (string, error) {
		project, err := resolve(ctx, key, scope)
		s.record("resolve", err)
		return project, err
	}
	a.rate = func(ctx context.Context, project string) (bool, error) {
		ok, err := rate(ctx, project)
		s.record("rate", err)
		return ok, err
	}
}

func (s *openLoopStore) report(t *testing.T, reader, writer *pgxpool.Pool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t.Logf("store failures by stage and category: %v", s.failures)
	for name, pool := range map[string]*pgxpool.Pool{"reader": reader, "writer": writer} {
		stat := pool.Stat()
		t.Logf("pool=%s acquisitions=%d empty=%d canceled=%d total_acquire_time=%s", name,
			stat.AcquireCount(), stat.EmptyAcquireCount(), stat.CanceledAcquireCount(), stat.AcquireDuration())
	}
}

func TestOpenLoopStorePropagatesStageFailures(t *testing.T) {
	a := newProjectAdmission(4, 32, func(context.Context, [32]byte, string) (string, error) {
		return "", context.DeadlineExceeded
	})
	a.rate = func(context.Context, string) (bool, error) { return false, context.Canceled }
	s := &openLoopStore{}
	s.observe(a)
	if _, err := a.resolve(t.Context(), [32]byte{}, admissionWriteScope); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal("authorization error lost")
	}
	if allowed, err := a.rate(t.Context(), "fixture"); allowed || !errors.Is(err, context.Canceled) {
		t.Fatal("rate failure admitted")
	}
	if s.failures["resolve/deadline_exceeded"] != 1 || s.failures["rate/context_cancelled"] != 1 {
		t.Fatal(s.failures)
	}
}
