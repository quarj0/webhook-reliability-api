package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestIntakeRejectionDiagnosticsClassifyActualResponses(t *testing.T) {
	var counters intakeRejectionCounters
	gate := newProjectAdmission(1, 1, func(context.Context, [32]byte, string) (string, error) {
		return "private-project", nil
	})
	req := httptest.NewRequest(http.MethodPost, "/private-payload", nil)
	req.Header.Set("Authorization", "Bearer whrk_private_secret")
	cases := []struct {
		name string
		handler http.HandlerFunc
		status int
		retry string
		label string
	}{
		{"auth per-key", func(w http.ResponseWriter, _ *http.Request) {
			gate.reject(w, 503, "auth_per_key")
		}, 503, "1", "503_auth_per_key"},
		{"auth global", func(w http.ResponseWriter, _ *http.Request) {
			gate.reject(w, 503, "auth_global")
		}, 503, "1", "503_auth_global"},
		{"auth wait", func(w http.ResponseWriter, _ *http.Request) {
			gate.reject(w, 503, "auth_bounded_wait")
		}, 503, "1", "503_auth_bounded_wait"},
		{"project concurrency", func(w http.ResponseWriter, _ *http.Request) {
			gate.reject(w, 429, "project_slots")
		}, 429, "1", "429_project_concurrency"},
		{"project global", func(w http.ResponseWriter, _ *http.Request) {
			gate.reject(w, 503, "project_slots")
		}, 503, "1", "503_project_slots"},
		{"writer queue", func(w http.ResponseWriter, _ *http.Request) {
			gate.reject(w, 503, "writer_queue")
		}, 503, "1", "503_writer_queue"},
		{"handler slots", bounded(make(chan struct{}), func(http.ResponseWriter, *http.Request) {
			t.Fatal("unavailable handler admitted")
		}), 503, "1", "503_handler_slots"},
		{"quota", func(w http.ResponseWriter, _ *http.Request) {
			writeStoreError(w, errQuota)
		}, 429, "60", "429_quota"},
		{"hold busy", func(w http.ResponseWriter, _ *http.Request) {
			writeStoreError(w, errCreditHoldBusy)
		}, 429, "1", "429_credit_hold_busy"},
		{"hold full", func(w http.ResponseWriter, _ *http.Request) {
			writeStoreError(w, errCreditHoldFull)
		}, 429, "60", "429_credit_hold_full"},
		{"unconfirmed", func(w http.ResponseWriter, _ *http.Request) {
			writeStoreError(w, errors.New("private DB detail"))
		}, 503, "1", "503_store_unconfirmed"},
		{"unexpected status", func(w http.ResponseWriter, _ *http.Request) {
			markIntakeRejection(w, intakeQuota)
			w.WriteHeader(503)
			w.WriteHeader(429)
		}, 503, "", "503_other"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			w := httptest.NewRecorder()
			counters.observe(intakeTiming(tc.handler))(w, req)
			if w.Code != tc.status || w.Header().Get("Retry-After") != tc.retry {
				t.Fatalf("response changed: %d %q", w.Code, w.Header().Get("Retry-After"))
			}
			if got := counters.snapshot(); got != tc.label+"=1" {
				t.Fatalf("incorrect or non-private counter: %q", got)
			}
			if counters.snapshot() != "" {
				t.Fatal("counter repeated after drain")
			}
		})
	}
}

func TestIntakeRejectionDiagnosticsRouteAdmissionAndCancellation(t *testing.T) {
	var counters intakeRejectionCounters
	gate := newProjectAdmission(1, 1, func(context.Context, [32]byte, string) (string, error) {
		return "", errors.New("private database detail")
	})
	handler := api{publicV2API: true, publicProjectAPI: true, admission: gate, intakeDiagnostics: &counters}.routes()
	for _, path := range []string{"/api/v1/events/", "/go/api/v1/events/", "/api/v2/events/"} {
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader("{}"))
		req.Header.Set("Authorization", "Bearer whrk_private_secret")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != 503 || w.Header().Get("Retry-After") != "1" {
			t.Fatalf("route response differs: %d", w.Code)
		}
	}
	if got := counters.snapshot(); got != "503_auth_lookup_unconfirmed=3" {
		t.Fatalf("route counter differs: %q", got)
	}

	gate.resolve = func(context.Context, [32]byte, string) (string, error) { return "project", nil }
	gate.rate = func(context.Context, string) (bool, error) { return false, nil }
	req := httptest.NewRequest(http.MethodPost, "/api/v2/events/", nil)
	req.Header.Set("Authorization", "Bearer whrk_private_secret")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, req)
	if w.Code != 429 || w.Header().Get("Retry-After") != "60" ||
		counters.snapshot() != "429_project_rate=1" {
		t.Fatal("rate response or count differs")
	}

	gate.rate = func(context.Context, string) (bool, error) { return false, context.DeadlineExceeded }
	w = httptest.NewRecorder()
	handler.ServeHTTP(w, req)
	if w.Code != 503 || counters.snapshot() != "503_rate_check_unconfirmed=1" {
		t.Fatal("rate error double counted as store failure")
	}

	gate.enableBoundedAuthWait(250*time.Millisecond, 8, 4)
	ctx, cancel := context.WithCancel(req.Context())
	cancel()
	w = httptest.NewRecorder()
	handler.ServeHTTP(w, req.WithContext(ctx))
	if w.Code != 503 || counters.snapshot() != "503_auth_bounded_wait=1" {
		t.Fatal("canceled request generated a duplicate or incorrect outcome")
	}

	// Successful responses and hints without a final error never count.
	counters.observe(func(w http.ResponseWriter, _ *http.Request) {
		markIntakeRejection(w, intakeStoreUnconfirmed)
		_, _ = w.Write([]byte("ok"))
		w.WriteHeader(503)
	})(httptest.NewRecorder(), req)
	if counters.snapshot() != "" {
		t.Fatal("non-error final response counted")
	}
}

func TestIntakeRejectionDiagnosticsConcurrentDrain(t *testing.T) {
	var counters intakeRejectionCounters
	var workers sync.WaitGroup
	for range 128 {
		workers.Add(1)
		go func() {
			defer workers.Done()
			counters.observe(func(w http.ResponseWriter, _ *http.Request) {
				writeStoreError(w, errQuota)
			})(httptest.NewRecorder(), httptest.NewRequest(http.MethodPost, "/", nil))
		}()
	}
	workers.Wait()
	var records []string
	counters.flush(func(line string) { records = append(records, line) })
	counters.flush(func(line string) { records = append(records, line) })
	if len(records) != 1 || records[0] != "intake_rejections_60s 429_quota=128" {
		t.Fatalf("concurrent count or emitted fields differ: %q", records)
	}
}
