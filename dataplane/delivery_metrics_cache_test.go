package main

import (
	"context"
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
