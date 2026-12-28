package main

import (
	"net/http"
	"testing"
	"time"
)

func TestDeliveryRetryPolicy(t *testing.T) {
	now := time.Date(2026, 11, 25, 0, 0, 0, 0, time.UTC)
	tests := []struct {
		name, outcome, retryAfter string
		attempt, status           int
		minimum, maximum          time.Duration
	}{
		{name: "transport timeout", outcome: "retry", attempt: 1, minimum: 30 * time.Second, maximum: 36 * time.Second},
		{name: "successful response on final attempt", outcome: "delivered", attempt: 6, status: http.StatusNoContent},
		{name: "redirect is terminal", outcome: "failed", attempt: 1, status: http.StatusTemporaryRedirect},
		{name: "retry budget exhausted", outcome: "failed", attempt: 6, status: http.StatusServiceUnavailable},
		{name: "retry-after cap", outcome: "retry", attempt: 1, status: http.StatusTooManyRequests,
			retryAfter: "999999", minimum: 24 * time.Hour, maximum: 24 * time.Hour},
		{name: "retry-after max uint64", outcome: "retry", attempt: 1, status: http.StatusTooManyRequests,
			retryAfter: "18446744073709551615", minimum: 24 * time.Hour, maximum: 24 * time.Hour},
		{name: "retry-after timestamp", outcome: "retry", attempt: 1, status: http.StatusServiceUnavailable,
			retryAfter: now.Add(time.Minute).Format(http.TimeFormat), minimum: time.Minute, maximum: time.Minute},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			var result deliveryResult
			if tt.status != 0 {
				result.status = &tt.status
			}
			result.classify(tt.attempt, tt.retryAfter, now)
			if result.outcome != tt.outcome || result.retryDelay < tt.minimum || result.retryDelay > tt.maximum {
				t.Fatalf("outcome=%s delay=%s, want %s with %s to %s", result.outcome, result.retryDelay,
					tt.outcome, tt.minimum, tt.maximum)
			}
		})
	}
}

func TestDeliveryExtendedRecoveryPolicy(t *testing.T) {
	now := time.Date(2026, 11, 29, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name                      string
		status, attempt           int
		age                       time.Duration
		retryAfter, failure, want string
	}{
		{"multi-day HTTP outage", 503, 9, 3 * 24 * time.Hour, "", "", "retry"},
		{"multi-day network outage", 0, 10, 3 * 24 * time.Hour, "", "", "retry"},
		{"permanent missing route", 404, 1, time.Hour, "", "", "failed"},
		{"invalid credentials", 401, 1, time.Hour, "", "", "failed"},
		{"network policy", 0, 1, time.Hour, "", "network_policy", "failed"},
		{"infrastructure deferral", 0, 32, 8 * 24 * time.Hour, "", "proxy_unavailable", "deferred"},
		{"maximum attempts", 503, 32, time.Hour, "", "", "failed"},
		{"window expires before next retry", 503, 9, extendedRecoveryWindow - time.Hour, "", "", "failed"},
		{"Retry-After extends past window", 429, 9, extendedRecoveryWindow - 12*time.Hour, "86400", "", "failed"},
		{"recovery before cutoff", 204, 10, 3 * 24 * time.Hour, "", "", "delivered"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := deliveryResult{failureType: tc.failure}
			if tc.status != 0 {
				r.status = &tc.status
			}
			r.classifyExtended(tc.attempt, tc.retryAfter, now, now.Add(-tc.age))
			if r.outcome != tc.want {
				t.Fatalf("outcome=%s want=%s", r.outcome, tc.want)
			}
			if tc.want == "retry" && (r.retryDelay < 6*time.Hour || r.retryDelay > 8*time.Hour) {
				t.Fatalf("unbounded or short retry: %s", r.retryDelay)
			}
		})
	}
}

func TestRequestedRetryAfterUnsignedBounds(t *testing.T) {
	now := time.Date(2026, 12, 26, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		value string
		want  time.Duration
	}{
		{"0", 0},
		{"1", time.Second},
		{"86399", maxDeliveryRetryAfter - time.Second},
		{"86400", maxDeliveryRetryAfter},
		{"86401", maxDeliveryRetryAfter},
		{"9223372036854775808", maxDeliveryRetryAfter},
		{"18446744073709551615", maxDeliveryRetryAfter},
		{"18446744073709551616", 0},
		{"-1", 0},
	} {
		if got := requestedDelay(tc.value, now); got != tc.want {
			t.Fatalf("Retry-After %q: got %s, want %s", tc.value, got, tc.want)
		}
	}
}
