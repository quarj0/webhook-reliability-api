package main

import (
	"context"
	"strconv"
	"sync"
	"time"

	"golang.org/x/sync/singleflight"
)

const (
	deliveryMetricsTTL      = 3 * time.Second
	deliveryMetricsCacheMax = 128
)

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

type cachedDeliveryMetrics struct {
	source deliveryMetricsSource
	mu     sync.Mutex
	items  map[metricsCacheKey]metricsCacheEntry
	loads  singleflight.Group
}

func newCachedDeliveryMetrics(source deliveryMetricsSource) *cachedDeliveryMetrics {
	return &cachedDeliveryMetrics{
		source: source,
		items:  make(map[metricsCacheKey]metricsCacheEntry),
	}
}

func (s *cachedDeliveryMetrics) deliveryMetrics(ctx context.Context, digest [32]byte, days int) (deliveryMetricsSnapshot, error) {
	// Validate every request against PostgreSQL, including hits for this tenant.
	project, err := s.source.authorizeMetrics(ctx, digest)
	if err != nil {
		return deliveryMetricsSnapshot{}, err
	}
	key := metricsCacheKey{project, days}
	if snapshot, found := s.get(key); found {
		return snapshot, nil
	}

	value, err, _ := s.loads.Do(project+"/"+strconv.Itoa(days), func() (any, error) {
		if snapshot, found := s.get(key); found {
			return snapshot, nil
		}
		started := time.Now()
		snapshot, err := s.source.projectDeliveryMetrics(ctx, project, days)
		if err != nil {
			return nil, err
		}
		s.put(key, metricsCacheEntry{snapshot, started.Add(deliveryMetricsTTL)})
		return snapshot, nil
	})
	if err != nil {
		return deliveryMetricsSnapshot{}, err
	}
	if err := ctx.Err(); err != nil {
		return deliveryMetricsSnapshot{}, err
	}
	return value.(deliveryMetricsSnapshot), nil
}

func (s *cachedDeliveryMetrics) get(key metricsCacheKey) (deliveryMetricsSnapshot, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()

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

	if len(s.items) == deliveryMetricsCacheMax {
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
