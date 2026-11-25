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
