package main

import (
	"context"
	"errors"
	"sync"
	"time"
)

const (
	deliveryMetricsTTL      = 3 * time.Second
	deliveryMetricsCacheMax = 128
	// Match the existing HTTP metrics route's concurrency budget even when
	// clients cancel and release their HTTP slots before a shared load ends.
	deliveryMetricsMaxLoads    = 2
	deliveryMetricsLoadTimeout = 2 * time.Second
)

var errMetricsBusy = errors.New("delivery metric reads are busy")

type deliveryMetricsSource interface {
	authorizeMetrics(context.Context, [32]byte) (string, error)
	projectDeliveryMetrics(context.Context, string, int) (deliveryMetricsSnapshot, error)
}

type metricsCacheKey struct {
	project string
	days    int
}

type metricsCacheEntry struct {
	snapshot  deliveryMetricsSnapshot
	expiresAt time.Time
}

// A single promise for the exact authorized project/window. A canceled reader
// does not retain a waiter object or affect other readers of the same snapshot.
type metricsLoad struct {
	done     chan struct{}
	snapshot deliveryMetricsSnapshot
	err      error
}

type cachedDeliveryMetrics struct {
	source deliveryMetricsSource
	mu     sync.Mutex
	items  map[metricsCacheKey]metricsCacheEntry
	loads  map[metricsCacheKey]*metricsLoad
}

func newCachedDeliveryMetrics(source deliveryMetricsSource) *cachedDeliveryMetrics {
	return &cachedDeliveryMetrics{
		source: source,
		items:  make(map[metricsCacheKey]metricsCacheEntry),
		loads:  make(map[metricsCacheKey]*metricsLoad),
	}
}

func (s *cachedDeliveryMetrics) deliveryMetrics(ctx context.Context, digest [32]byte, days int) (deliveryMetricsSnapshot, error) {
	// Validate every request against PostgreSQL, including hits for this tenant.
	project, err := s.source.authorizeMetrics(ctx, digest)
	if err != nil {
		return deliveryMetricsSnapshot{}, err
	}
	if err := ctx.Err(); err != nil {
		return deliveryMetricsSnapshot{}, err
	}
	key := metricsCacheKey{project, days}
	s.mu.Lock()
	if snapshot, found := s.getLocked(key); found {
		s.mu.Unlock()
		return snapshot, nil
	}
	load := s.loads[key]
	if load == nil {
		if len(s.loads) >= deliveryMetricsMaxLoads {
			s.mu.Unlock()
			return deliveryMetricsSnapshot{}, errMetricsBusy
		}
		load = &metricsLoad{done: make(chan struct{})}
		s.loads[key] = load
		go s.load(key, load)
	}
	s.mu.Unlock()
	select {
	case <-ctx.Done():
		return deliveryMetricsSnapshot{}, ctx.Err()
	case <-load.done:
		if err := ctx.Err(); err != nil {
			return deliveryMetricsSnapshot{}, err
		}
		return load.snapshot, load.err
	}
}

func (s *cachedDeliveryMetrics) load(key metricsCacheKey, load *metricsLoad) {
	// Authorization already selected the exact scope; the snapshot query
	// accepts only that project/window, never the initiating credential.
	// Keep shared work independent of a single caller but strictly bounded.
	ctx, cancel := context.WithTimeout(context.Background(), deliveryMetricsLoadTimeout)
	defer cancel()
	started := time.Now()
	snapshot, err := s.source.projectDeliveryMetrics(ctx, key.project, key.days)
	if err == nil {
		err = ctx.Err()
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if err == nil {
		// Age begins at query start, not at the return or next cache hit.
		s.putLocked(key, metricsCacheEntry{snapshot, started.Add(deliveryMetricsTTL)})
	}
	load.snapshot, load.err = snapshot, err
	delete(s.loads, key)
	close(load.done)
}

func (s *cachedDeliveryMetrics) get(key metricsCacheKey) (deliveryMetricsSnapshot, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.getLocked(key)
}
func (s *cachedDeliveryMetrics) getLocked(key metricsCacheKey) (deliveryMetricsSnapshot, bool) {
	entry, exists := s.items[key]
	if !exists {
		return deliveryMetricsSnapshot{}, false
	}
	if !time.Now().Before(entry.expiresAt) {
		delete(s.items, key)
		return deliveryMetricsSnapshot{}, false
	}
	return entry.snapshot, true
}

func (s *cachedDeliveryMetrics) put(key metricsCacheKey, entry metricsCacheEntry) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.putLocked(key, entry)
}
func (s *cachedDeliveryMetrics) putLocked(key metricsCacheKey, entry metricsCacheEntry) {
	if _, exists := s.items[key]; !exists && len(s.items) >= deliveryMetricsCacheMax {
		var oldestKey metricsCacheKey
		var oldestExpiry time.Time
		for candidate, current := range s.items {
			if oldestExpiry.IsZero() || current.expiresAt.Before(oldestExpiry) {
				oldestKey, oldestExpiry = candidate, current.expiresAt
			}
		}
		delete(s.items, oldestKey)
	}
	s.items[key] = entry
}
