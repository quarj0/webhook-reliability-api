package main

import (
	"math/rand/v2"
	"net/http"
	"strconv"
	"strings"
	"time"
)

const (
	maxDeliveryRetryAfter = 24 * time.Hour
	infrastructureDelay   = time.Minute
)

var retrySchedule = [...]time.Duration{
	30 * time.Second, 2 * time.Minute, 10 * time.Minute, time.Hour, 6 * time.Hour,
}

func (r *deliveryResult) classify(attempt int, retryAfter string, now time.Time) {
	if r.status != nil && *r.status >= 200 && *r.status < 300 {
		r.outcome = "delivered"
		return
	}
	r.outcome = "failed"
	switch r.failureType {
	case "proxy_unavailable", "proxy_tunnel_unconfirmed", "destination_config_unavailable":
		r.outcome = "deferred"
		r.retryDelay = infrastructureDelay + rand.N(infrastructureDelay/5)
		return
	case "network_policy":
		return
	}
	if r.status != nil {
		r.failureType = "receiver_http"
	} else {
		r.failureType = "transport_or_unknown"
	}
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
		// Guard the unsigned value before conversion; a malicious Retry-After
		// cannot wrap a signed duration or shorten an otherwise eligible retry.
		if seconds >= uint64(maxDeliveryRetryAfter/time.Second) {
			return maxDeliveryRetryAfter
		}
		return time.Duration(seconds) * time.Second
	}
	if date, err := http.ParseTime(value); err == nil {
		return min(date.Sub(now), maxDeliveryRetryAfter)
	}
	return 0
}

// Extended recovery is deliberately bounded. It applies only to temporary
// receiver failures, not policy denials, permanent HTTP errors, or manual
// replay. A delayed worker may make a final attempt after the scheduling
// horizon; no further receiver retry is scheduled beyond it.
const (
	extendedRecoveryWindow = 7 * 24 * time.Hour
	extendedRecoveryAttempts = 32
)

func (r *deliveryResult) classifyExtended(attempt int, retryAfter string, now, createdAt time.Time) {
	r.classify(attempt,retryAfter,now)
	if r.outcome=="delivered" || r.outcome=="deferred" || r.failureType=="network_policy" {return}
	if r.status!=nil && !retryableHTTPStatus(*r.status) {return}
	if attempt>=extendedRecoveryAttempts {
		r.outcome="failed"
		r.retryDelay=0
		return
	}
	if attempt>len(retrySchedule) {
		base:=retrySchedule[len(retrySchedule)-1]
		r.retryDelay=max(base+rand.N(base/5),requestedDelay(retryAfter,now))
	}
	// Use the original event creation time, not the most recent failure.
	// Do not shorten Retry-After merely to fit the remaining window.
	if !now.Add(r.retryDelay).Before(createdAt.Add(extendedRecoveryWindow)) {
		r.outcome="failed"
		r.retryDelay=0
		return
	}
	r.outcome="retry"
}
