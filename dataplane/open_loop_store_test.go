package main

import (
	"context"
	"errors"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// Record bounded categories only. The fixture still returns the original
// errors to the HTTP layer, including any ambiguous acknowledgement.
type openLoopStore struct {
	ingressStore
	mu       sync.Mutex
	failures map[string]int
	timings  map[string][]float64
}

func (s *openLoopStore) record(stage string, err error, elapsed time.Duration) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.timings == nil {
		s.timings = make(map[string][]float64)
	}
	s.timings[stage] = append(s.timings[stage], float64(elapsed.Microseconds())/1000)
	if err == nil {
		return
	}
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
	started := time.Now()
	events, duplicate, err := s.ingressStore.accept(ctx, key, input)
	s.record("persist", err, time.Since(started))
	return events, duplicate, err
}

func (s *openLoopStore) observe(a *projectAdmission) {
	resolve, rate := a.resolve, a.rate
	a.resolve = func(ctx context.Context, key [32]byte, scope string) (string, error) {
		started := time.Now()
		project, err := resolve(ctx, key, scope)
		s.record("resolve", err, time.Since(started))
		return project, err
	}
	// Default admission can intentionally omit a rate reservation. Test
	// instrumentation must not invent one or turn nil into a panicking call.
	if rate != nil {
		a.rate = func(ctx context.Context, project string) (bool, error) {
			started := time.Now()
			ok, err := rate(ctx, project)
			s.record("rate", err, time.Since(started))
			return ok, err
		}
	}
}

func (s *openLoopStore) report(t *testing.T, reader, writer *pgxpool.Pool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t.Logf("store failures by stage and category: %v", s.failures)
	for _, stage := range []string{"resolve", "rate", "persist"} {
		if samples := s.timings[stage]; len(samples) > 0 {
			slices.Sort(samples)
			t.Logf("store stage=%s n=%d p50=%.2fms p95=%.2fms p99=%.2fms", stage, len(samples), loadPercentile(samples, .5), loadPercentile(samples, .95), loadPercentile(samples, .99))
		}
	}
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

func TestOpenLoopStorePreservesAbsentRateGate(t *testing.T) {
	a := newProjectAdmission(4, 32, func(context.Context, [32]byte, string) (string, error) { return "fixture", nil })
	(&openLoopStore{}).observe(a)
	if a.rate != nil {
		t.Fatal("instrumentation introduced an absent rate gate")
	}
}
