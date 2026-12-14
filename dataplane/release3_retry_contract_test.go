package main

import (
	"net/http"
	"testing"
	"time"
)

// These boundary tests pin the existing retry contract before Release 3
// introduces customer-configurable delivery policies.
func TestRelease3StandardRetryBoundaries(t *testing.T) {
	now := time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC)
	for _, status := range []int{408, 409, 425, 429, 500, 502, 503, 504, 599} {
		for i, base := range retrySchedule {
			r := deliveryResult{status: &status}
			r.classify(i+1, "", now)
			if r.outcome != "retry" || r.retryDelay < base || r.retryDelay >= base+base/5 {
				t.Fatalf("HTTP %d attempt %d: outcome=%s delay=%s, want retry in [%s, %s)", status, i+1, r.outcome, r.retryDelay, base, base+base/5)
			}
		}
		r := deliveryResult{status: &status}
		r.classify(len(retrySchedule)+1, "86400", now)
		if r.outcome != "failed" || r.retryDelay != 0 {
			t.Fatalf("HTTP %d: exhausted budget must be terminal: %+v", status, r)
		}
	}
	for _, status := range []int{301, 307, 400, 401, 403, 404, 410, 422, 499} {
		r := deliveryResult{status: &status}
		r.classify(1, "86400", now)
		if r.outcome != "failed" || r.retryDelay != 0 {
			t.Fatalf("HTTP %d: permanent response must be terminal: %+v", status, r)
		}
	}
}

func TestRelease3RetryAfterBoundaries(t *testing.T) {
	now := time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name, header string
		minimum, maximum time.Duration
	}{
		{"zero", "0", 30*time.Second, 36*time.Second},
		{"past date", now.Add(-time.Hour).Format(http.TimeFormat), 30*time.Second, 36*time.Second},
		{"malformed", "invalid", 30*time.Second, 36*time.Second},
		{"negative", "-60", 30*time.Second, 36*time.Second},
		{"valid delta", " 120 ", 2*time.Minute, 2*time.Minute},
		{"valid date", now.Add(2*time.Minute).Format(http.TimeFormat), 2*time.Minute, 2*time.Minute},
		{"delta capped", "86401", maxDeliveryRetryAfter, maxDeliveryRetryAfter},
		{"date capped", now.Add(48*time.Hour).Format(http.TimeFormat), maxDeliveryRetryAfter, maxDeliveryRetryAfter},
	} {
		t.Run(tc.name, func(t *testing.T) {
			status := http.StatusTooManyRequests
			r := deliveryResult{status: &status}
			r.classify(1, tc.header, now)
			if r.outcome != "retry" || r.retryDelay < tc.minimum || r.retryDelay > tc.maximum {
				t.Fatalf("outcome=%s delay=%s; expected retry in [%s, %s]", r.outcome, r.retryDelay, tc.minimum, tc.maximum)
			}
		})
	}
}

func TestRelease3ExtendedRecoveryCutoffs(t *testing.T) {
	now := time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name string
		status, attempt int
		remaining time.Duration
		failure, want string
		wantDelay time.Duration
	}{
		{"one second before horizon", 503, 9, 24*time.Hour+time.Second, "", "retry", 24*time.Hour},
		{"exact horizon", 503, 9, 24*time.Hour, "", "failed", 0},
		{"one second beyond horizon", 503, 9, 24*time.Hour-time.Second, "", "failed", 0},
		{"penultimate receiver attempt", 503, extendedRecoveryAttempts-1, 48*time.Hour, "", "retry", 24*time.Hour},
		{"final receiver attempt", 503, extendedRecoveryAttempts, 48*time.Hour, "", "failed", 0},
		{"late success", 204, extendedRecoveryAttempts, -time.Hour, "", "delivered", 0},
		{"permanent error", 401, 1, 48*time.Hour, "", "failed", 0},
		{"network policy denied", 0, 1, 48*time.Hour, "network_policy", "failed", 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := deliveryResult{failureType: tc.failure}
			if tc.status != 0 {
				r.status = &tc.status
			}
			r.classifyExtended(tc.attempt, "86400", now, now.Add(-extendedRecoveryWindow+tc.remaining))
			if r.outcome != tc.want || r.retryDelay != tc.wantDelay {
				t.Fatalf("outcome=%s delay=%s; expected %s, %s", r.outcome, r.retryDelay, tc.want, tc.wantDelay)
			}
		})
	}
}
