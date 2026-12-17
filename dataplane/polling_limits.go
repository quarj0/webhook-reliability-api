package main

import (
	"strings"
	"sync"
	"time"
)

const (
	defaultMaxPollBatchBytes    = 512 * 1024 // 512 KiB conservative batch cap
	pollEventEnvelopeOverhead   = 256        // fixed metadata and response framing, excluding event type
	defaultEmptyPollRateLimit   = 60         // empty polls per window per consumer
	defaultEmptyPollRateWindow  = time.Minute
	defaultPollingLimiterMaxKey = 16384
)

// trimPollingBatchByBytes enforces a conservative response byte budget while
// always returning at least the first event to prevent head-of-line stalling.
func trimPollingBatchByBytes(events []pollingEvent, maxBytes int) []pollingEvent {
	if len(events) <= 1 || maxBytes <= 0 {
		return events
	}
	total := 0
	for i, ev := range events {
		// Printable ASCII event types need one extra byte per quote or backslash.
		size := len(ev.Payload) + pollEventEnvelopeOverhead + 2 + len(ev.Type) +
			strings.Count(ev.Type, `"`) + strings.Count(ev.Type, `\`)
		if i > 0 && total+size > maxBytes {
			return events[:i]
		}
		total += size
	}
	return events
}

type pollRateBucket struct {
	count   int
	resetAt time.Time
}

// pollingRateLimiter bounds per-consumer request rate with a hard key cap so
// memory cannot grow unboundedly under high consumer churn.
type pollingRateLimiter struct {
	mu      sync.Mutex
	limit   int
	window  time.Duration
	maxKeys int
	buckets map[string]pollRateBucket
}

func newPollingRateLimiter(limit int, window time.Duration, maxKeys int) *pollingRateLimiter {
	if limit <= 0 {
		limit = defaultEmptyPollRateLimit
	}
	if window <= 0 {
		window = defaultEmptyPollRateWindow
	}
	if maxKeys <= 0 {
		maxKeys = defaultPollingLimiterMaxKey
	}
	return &pollingRateLimiter{
		limit:   limit,
		window:  window,
		maxKeys: maxKeys,
		buckets: make(map[string]pollRateBucket),
	}
}

func (l *pollingRateLimiter) allow(key string, now time.Time) (bool, time.Duration) {
	l.mu.Lock()
	defer l.mu.Unlock()

	b, exists := l.buckets[key]
	if !exists || !now.Before(b.resetAt) {
		if !exists && len(l.buckets) >= l.maxKeys {
			// Sweep expired entries before rejecting new keys.
			for k, existing := range l.buckets {
				if !now.Before(existing.resetAt) {
					delete(l.buckets, k)
				}
			}
			if len(l.buckets) >= l.maxKeys {
				return false, l.window
			}
		}
		l.buckets[key] = pollRateBucket{count: 1, resetAt: now.Add(l.window)}
		return true, 0
	}

	if b.count >= l.limit {
		return false, b.resetAt.Sub(now)
	}
	b.count++
	l.buckets[key] = b
	return true, 0
}
