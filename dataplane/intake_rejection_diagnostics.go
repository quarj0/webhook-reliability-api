package main

import (
	"context"
	"fmt"
	"net/http"
	"strings"
	"sync/atomic"
	"time"
)

// Only these fixed, code-owned classes can reach the periodic log. No
// request headers, body, credential, project, destination or client IP.
type intakeRejectionClass uint8

const (
	intakeUnknown intakeRejectionClass = iota
	intakeAuthPerKey
	intakeAuthGlobal
	intakeAuthWait
	intakeProjectConcurrency
	intakeProjectBusy
	intakeWriterQueue
	intakeHandlerSlots
	intakeRateLimit
	intakeWorkspaceRate
	intakeAuthUnconfirmed
	intakeRateUnconfirmed
	intakeSourceUnconfirmed
	intakeMTLSAuthSlots
	intakeMTLSLookupUnconfirmed
	intakeStoreUnconfirmed
	intakeQuota
	intakeHoldBusy
	intakeHoldFull
	intakeBatchUnavailable
	intakeOther429
	intakeOther503
	intakeClassCount
)

var intakeRejectionLabels = [intakeClassCount]string{
	intakeAuthPerKey: "503_auth_per_key",
	intakeAuthGlobal: "503_auth_global",
	intakeAuthWait: "503_auth_bounded_wait",
	intakeProjectConcurrency: "429_project_concurrency",
	intakeProjectBusy: "503_project_slots",
	intakeWriterQueue: "503_writer_queue",
	intakeHandlerSlots: "503_handler_slots",
	intakeRateLimit: "429_project_rate",
	intakeWorkspaceRate: "429_workspace_events",
	intakeAuthUnconfirmed: "503_auth_lookup_unconfirmed",
	intakeRateUnconfirmed: "503_rate_check_unconfirmed",
	intakeSourceUnconfirmed: "503_source_lookup_unconfirmed",
	intakeMTLSAuthSlots: "503_mtls_auth_slots",
	intakeMTLSLookupUnconfirmed: "503_mtls_lookup_unconfirmed",
	intakeStoreUnconfirmed: "503_store_unconfirmed",
	intakeQuota: "429_quota",
	intakeHoldBusy: "429_credit_hold_busy",
	intakeHoldFull: "429_credit_hold_full",
	intakeBatchUnavailable: "503_inbound_batch_unavailable",
	intakeOther429: "429_other",
	intakeOther503: "503_other",
}

type intakeRejectionCounters struct {
	counts [intakeClassCount]atomic.Uint64
}

// Snapshot exchanges counters rather than loading and later resetting them;
// updates racing the interval belong to exactly one interval per class.
func (c *intakeRejectionCounters) snapshot() string {
	var fields []string
	for class := intakeUnknown + 1; class < intakeClassCount; class++ {
		if count := c.counts[class].Swap(0); count != 0 {
			fields = append(fields, fmt.Sprintf("%s=%d", intakeRejectionLabels[class], count))
		}
	}
	return strings.Join(fields, " ")
}

func (c *intakeRejectionCounters) flush(emit func(string)) {
	if report := c.snapshot(); report != "" {
		emit("intake_rejections_60s " + report)
	}
}

func (c *intakeRejectionCounters) run(ctx context.Context, emit func(string)) {
	ticker := time.NewTicker(time.Minute)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			c.flush(emit)
		}
	}
}

type intakeRejectionResponse struct {
	http.ResponseWriter
	counters *intakeRejectionCounters
	class intakeRejectionClass
	final bool
}

func (w *intakeRejectionResponse) Unwrap() http.ResponseWriter { return w.ResponseWriter }

func (w *intakeRejectionResponse) setIntakeClass(class intakeRejectionClass) {
	if !w.final && w.class == intakeUnknown && class > intakeUnknown && class < intakeClassCount {
		w.class = class
	}
}

func (w *intakeRejectionResponse) WriteHeader(status int) {
	if status >= 200 && !w.final {
		w.final = true
		class := w.class
		// Class names carry their expected status. Ignore a premature hint
		// if the eventual final status is different.
		if status == http.StatusTooManyRequests || status == http.StatusServiceUnavailable {
			prefix := "429_"
			fallback := intakeOther429
			if status == http.StatusServiceUnavailable {
				prefix = "503_"
				fallback = intakeOther503
			}
			if !strings.HasPrefix(intakeRejectionLabels[class], prefix) {
				class = fallback
			}
			w.counters.counts[class].Add(1)
		}
	}
	w.ResponseWriter.WriteHeader(status)
}

func (w *intakeRejectionResponse) Write(body []byte) (int, error) {
	if !w.final {
		w.WriteHeader(http.StatusOK)
	}
	return w.ResponseWriter.Write(body)
}

// A hint is recorded only on the response wrapper for an instrumented route.
// Unwrap the existing timing wrapper without changing its public header.
func markIntakeRejection(w http.ResponseWriter, class intakeRejectionClass) {
	for depth := 0; depth < 4 && w != nil; depth++ {
		if observed, ok := w.(interface{ setIntakeClass(intakeRejectionClass) }); ok {
			observed.setIntakeClass(class)
			return
		}
		unwrapped, ok := w.(interface{ Unwrap() http.ResponseWriter })
		if !ok {
			return
		}
		w = unwrapped.Unwrap()
	}
}

func (c *intakeRejectionCounters) observe(next http.HandlerFunc) http.HandlerFunc {
	if c == nil {
		return next
	}
	return func(w http.ResponseWriter, r *http.Request) {
		next(&intakeRejectionResponse{ResponseWriter: w, counters: c}, r)
	}
}
