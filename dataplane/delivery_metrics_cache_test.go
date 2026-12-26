package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type countingMetricsSource struct {
	authorizations atomic.Int32
	snapshots      atomic.Int32
	revoked        atomic.Bool
}

func (s *countingMetricsSource) authorizeMetrics(_ context.Context, _ [32]byte) (string, error) {
	s.authorizations.Add(1)
	if s.revoked.Load() {
		return "", errAuthorization
	}
	return "fixture-project", nil
}

func (s *countingMetricsSource) projectDeliveryMetrics(_ context.Context, project string, days int) (deliveryMetricsSnapshot, error) {
	s.snapshots.Add(1)
	return deliveryMetricsSnapshot{Project: project, Window: deliveryMetricsWindow{Days: days}}, nil
}

func TestDeliveryMetricsCacheSharesOnlySnapshotsAndExpiresThem(t *testing.T) {
	source := &countingMetricsSource{}
	cache := newCachedDeliveryMetrics(source)
	ctx := context.Background()

	var workers sync.WaitGroup
	for range 16 {
		workers.Go(func() {
			got, err := cache.deliveryMetrics(ctx, [32]byte{}, 7)
			if err != nil || got.Project != "fixture-project" || got.Window.Days != 7 {
				t.Errorf("unexpected shared snapshot %+v: %v", got, err)
			}
		})
	}
	workers.Wait()
	if authorizations, snapshots := source.authorizations.Load(), source.snapshots.Load(); authorizations != 16 || snapshots != 1 {
		t.Fatalf("got %d authorizations and %d snapshots, want 16 and 1", authorizations, snapshots)
	}

	if _, err := cache.deliveryMetrics(ctx, [32]byte{}, 30); err != nil {
		t.Fatal(err)
	}
	if source.snapshots.Load() != 2 {
		t.Fatal("different windows shared a snapshot")
	}
	key := metricsCacheKey{"fixture-project", 7}
	cache.put(key, metricsCacheEntry{expiresAt: time.Now().Add(-time.Nanosecond)})
	if _, err := cache.deliveryMetrics(ctx, [32]byte{}, 7); err != nil {
		t.Fatal(err)
	}
	if source.snapshots.Load() != 3 {
		t.Fatal("expired snapshot was reused")
	}

	source.revoked.Store(true)
	if _, err := cache.deliveryMetrics(ctx, [32]byte{}, 7); !errors.Is(err, errAuthorization) {
		t.Fatalf("cached snapshot bypassed authorization: %v", err)
	}
	if source.snapshots.Load() != 3 {
		t.Fatal("revoked key loaded a fresh snapshot")
	}
}

func TestDeliveryMetricsCacheCapacity(t *testing.T) {
	cache := newCachedDeliveryMetrics(&countingMetricsSource{})
	for i := range deliveryMetricsCacheMax + 3 {
		key := metricsCacheKey{fmt.Sprint(i), 7}
		cache.put(key, metricsCacheEntry{expiresAt: time.Now().Add(time.Duration(i) * time.Second)})
	}
	if len(cache.items) != deliveryMetricsCacheMax {
		t.Fatalf("cache retained %d entries at capacity %d", len(cache.items), deliveryMetricsCacheMax)
	}
	if _, exists := cache.items[metricsCacheKey{"0", 7}]; exists {
		t.Fatal("earliest expiry was not evicted")
	}
}

func TestHealthIdentifiesTheGoDataPlane(t *testing.T) {
	response := httptest.NewRecorder()
	api{}.routes().ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/health/", nil))
	if response.Code != http.StatusOK || response.Header().Get("X-Hookstride-Data-Plane") != "go" ||
		runtimeHealth()["runtime"] != "go" {
		t.Fatalf("missing Go runtime marker: status %d, headers %v", response.Code, response.Header())
	}
}

// A caller may disappear while a shared query is in progress. The surviving
// caller must still have its own authorization checked and receive the result.
type blockedMetricsSource struct {
	authorizations atomic.Int32
	snapshots      atomic.Int32
	started        chan string
	release        chan struct{}
	revoked        atomic.Bool
}

func (s *blockedMetricsSource) authorizeMetrics(_ context.Context, digest [32]byte) (string, error) {
	s.authorizations.Add(1)
	if s.revoked.Load() {
		return "", errAuthorization
	}
	return fmt.Sprintf("project-%d", digest[0]), nil
}
func (s *blockedMetricsSource) projectDeliveryMetrics(ctx context.Context, project string, days int) (deliveryMetricsSnapshot, error) {
	s.snapshots.Add(1)
	s.started <- project
	select {
	case <-ctx.Done():
		return deliveryMetricsSnapshot{}, ctx.Err()
	case <-s.release:
		return deliveryMetricsSnapshot{Project: project, Window: deliveryMetricsWindow{Days: days}}, nil
	}
}

type cacheTestResult struct {
	snapshot deliveryMetricsSnapshot
	err      error
}

func cacheTestRead(ctx context.Context, cache *cachedDeliveryMetrics, digest [32]byte, days int) <-chan cacheTestResult {
	ch := make(chan cacheTestResult, 1)
	go func() { got, err := cache.deliveryMetrics(ctx, digest, days); ch <- cacheTestResult{got, err} }()
	return ch
}
func awaitMetricsTestStart(t *testing.T, source *blockedMetricsSource) {
	t.Helper()
	select {
	case <-source.started:
	case <-time.After(time.Second):
		t.Fatal("shared query did not start")
	}
}
func awaitMetricsTestRead(t *testing.T, ch <-chan cacheTestResult) cacheTestResult {
	t.Helper()
	select {
	case result := <-ch:
		return result
	case <-time.After(time.Second):
		t.Fatal("canceled metrics waiter retained HTTP slot")
	}
	return cacheTestResult{}
}
func TestDeliveryMetricsCacheCanceledLeaderDoesNotCancelPeers(t *testing.T) {
	source := &blockedMetricsSource{started: make(chan string, 4), release: make(chan struct{})}
	release := sync.OnceFunc(func() { close(source.release) })
	defer release()
	cache := newCachedDeliveryMetrics(source)
	leader, cancelLeader := context.WithCancel(t.Context())
	defer cancelLeader()
	first := cacheTestRead(leader, cache, [32]byte{}, 7)
	awaitMetricsTestStart(t, source)
	follower, cancelFollower := context.WithCancel(t.Context())
	defer cancelFollower()
	second := cacheTestRead(follower, cache, [32]byte{}, 7)
	third := cacheTestRead(t.Context(), cache, [32]byte{}, 7)
	// The original shared work must outlive the initiating request. Check
	// canceled callers return even though the receiver still blocks.
	cancelLeader()
	if got := awaitMetricsTestRead(t, first); !errors.Is(got.err, context.Canceled) {
		t.Fatalf("leader err=%v", got.err)
	}
	cancelFollower()
	if got := awaitMetricsTestRead(t, second); !errors.Is(got.err, context.Canceled) {
		t.Fatalf("follower err=%v", got.err)
	}
	release()
	if got := awaitMetricsTestRead(t, third); got.err != nil || got.snapshot.Project != "project-0" {
		t.Fatalf("surviving peer failed: %+v", got)
	}
	if got := source.snapshots.Load(); got != 1 {
		t.Fatalf("expected one shared snapshot, got %d", got)
	}
	source.revoked.Store(true)
	if _, err := cache.deliveryMetrics(t.Context(), [32]byte{}, 7); !errors.Is(err, errAuthorization) {
		t.Fatalf("revoked caller read cached data: %v", err)
	}
}

func TestDeliveryMetricsCacheSharedLoadBudgetSurvivesCanceledRequests(t *testing.T) {
	source := &blockedMetricsSource{started: make(chan string, 8), release: make(chan struct{})}
	release := sync.OnceFunc(func() { close(source.release) })
	defer release()
	cache := newCachedDeliveryMetrics(source)
	key := "whrk_metrics-fixture"
	digest := sha256.Sum256([]byte(key))
	firstContext, cancelFirst := context.WithCancel(t.Context())
	defer cancelFirst()
	first := cacheTestRead(firstContext, cache, [32]byte{digest[0] + 1}, 7)
	awaitMetricsTestStart(t, source)
	second := cacheTestRead(t.Context(), cache, [32]byte{digest[0] + 2}, 7)
	awaitMetricsTestStart(t, source)
	cancelFirst()
	if got := awaitMetricsTestRead(t, first); !errors.Is(got.err, context.Canceled) {
		t.Fatalf("first read: %v", got.err)
	}
	// The HTTP slot may have returned, but the exact two shared queries
	// still consume the metric budget. Do not spawn stranded third work.
	handler := api{metrics: cache, publicV2API: true}.routes()
	req := httptest.NewRequest(http.MethodGet, "/api/v2/delivery-metrics/?days=7", nil)
	req.Header.Set("Authorization", "Bearer "+key)
	busy := httptest.NewRecorder()
	handler.ServeHTTP(busy, req)
	if busy.Code != 503 || busy.Header().Get("Retry-After") != "1" ||
		busy.Header().Get("Cache-Control") != "no-store" || source.snapshots.Load() != 2 {
		t.Fatalf("unbounded detached load or incorrect response: status=%d body=%s loads=%d", busy.Code, busy.Body, source.snapshots.Load())
	}
	var problem struct{ Code string }
	if err := json.Unmarshal(busy.Body.Bytes(), &problem); err != nil || problem.Code != "SERVICE_BUSY" {
		t.Fatalf("incorrect busy problem: %+v %v", problem, err)
	}
	release()
	if got := awaitMetricsTestRead(t, second); got.err != nil || got.snapshot.Project != fmt.Sprintf("project-%d", digest[0]+2) {
		t.Fatalf("unrelated project did not finish: %+v", got)
	}
	// The canceled project's own load may still be completing; wait until
	// both finish and verify capacity reuse cannot cross project/window.
	deadline := time.NewTimer(time.Second)
	defer deadline.Stop()
	for {
		cache.mu.Lock()
		pending := len(cache.loads)
		cache.mu.Unlock()
		if pending == 0 {
			break
		}
		select {
		case <-deadline.C:
			t.Fatal("shared load not released")
		case <-time.After(time.Millisecond):
		}
	}
	ok := httptest.NewRecorder()
	handler.ServeHTTP(ok, req)
	var snapshot deliveryMetricsSnapshot
	if err := json.Unmarshal(ok.Body.Bytes(), &snapshot); ok.Code != 200 || err != nil || snapshot.Project != fmt.Sprintf("project-%d", digest[0]) || snapshot.Window.Days != 7 {
		t.Fatalf("capacity reuse returned wrong scope: status=%d snapshot=%+v err=%v", ok.Code, snapshot, err)
	}
	if source.snapshots.Load() != 3 {
		t.Fatalf("third distinct project should make one new load: %d", source.snapshots.Load())
	}
}

func TestDeliveryMetricsCacheDetachedWorkHasFiniteDeadline(t *testing.T) {
	source := &blockedMetricsSource{started: make(chan string, 4), release: make(chan struct{})}
	release := sync.OnceFunc(func() { close(source.release) })
	defer release()
	cache := newCachedDeliveryMetrics(source)
	now := time.Now()
	result := cacheTestRead(t.Context(), cache, [32]byte{}, 7)
	awaitMetricsTestStart(t, source)
	select {
	case got := <-result:
		if !errors.Is(got.err, context.DeadlineExceeded) || time.Since(now) < deliveryMetricsLoadTimeout {
			t.Fatalf("shared load lost bounded deadline: %v after %v", got.err, time.Since(now))
		}
	case <-time.After(deliveryMetricsLoadTimeout + time.Second):
		t.Fatal("detached query did not terminate")
	}
	if _, found := cache.get(metricsCacheKey{"project-0", 7}); found {
		t.Fatal("failed query cached")
	}
	release()
	got := awaitMetricsTestRead(t, cacheTestRead(t.Context(), cache, [32]byte{}, 7))
	if got.err != nil || got.snapshot.Project != "project-0" || source.snapshots.Load() != 2 {
		t.Fatalf("deadline consumed capacity permanently: %+v", got)
	}
}

func TestDeliveryMetricsCacheReplacingEntryDoesNotEvictAnother(t *testing.T) {
	cache := newCachedDeliveryMetrics(&countingMetricsSource{})
	for i := range deliveryMetricsCacheMax {
		cache.put(metricsCacheKey{fmt.Sprint(i), 7}, metricsCacheEntry{expiresAt: time.Now().Add(time.Duration(i+1) * time.Second)})
	}
	cache.put(metricsCacheKey{"1", 7}, metricsCacheEntry{expiresAt: time.Now().Add(deliveryMetricsTTL)})
	if len(cache.items) != deliveryMetricsCacheMax {
		t.Fatalf("replacement changed bounded capacity: %d", len(cache.items))
	}
	if _, exists := cache.items[metricsCacheKey{"0", 7}]; !exists {
		t.Fatal("replacement evicted unrelated project")
	}
}
