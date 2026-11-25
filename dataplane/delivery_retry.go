package main

import (
	"math/rand/v2"
	"net/http"
	"strconv"
	"strings"
	"time"
)

const maxDeliveryRetryAfter = 24 * time.Hour

var retrySchedule = [...]time.Duration{
	30 * time.Second, 2 * time.Minute, 10 * time.Minute, time.Hour, 6 * time.Hour,
}

func (r *deliveryResult) classify(attempt int, retryAfter string, now time.Time) {
	if r.status != nil && *r.status >= 200 && *r.status < 300 {
		r.outcome = "delivered"
		return
	}
	r.outcome = "failed"
	if attempt > len(retrySchedule) || (r.status != nil && !retryableHTTPStatus(*r.status)) {
		return
	}
	r.outcome = "retry"
	base := retrySchedule[attempt-1]
	// Spread retries from a shared receiver outage without shortening Retry-After.
	r.retryDelay = max(base+rand.N(base/5), requestedDelay(retryAfter, now))
}

func retryableHTTPStatus(status int) bool {
	switch status {
	case 408, 409, 425, 429:
		return true
	default:
		return status >= 500 && status < 600
	}
}

func requestedDelay(value string, now time.Time) time.Duration {
	value = strings.TrimSpace(value)
	if seconds, err := strconv.ParseUint(value, 10, 64); err == nil {
		return time.Duration(min(seconds, uint64(maxDeliveryRetryAfter/time.Second))) * time.Second
	}
	if date, err := http.ParseTime(value); err == nil {
		return min(date.Sub(now), maxDeliveryRetryAfter)
	}
	return 0
}
