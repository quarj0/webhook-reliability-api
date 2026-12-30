package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestTrimPollingBatchByBytes(t *testing.T) {
	if got := trimPollingBatchByBytes(nil, 100); got != nil {
		t.Fatalf("expected nil for empty slice, got %v", got)
	}

	small := pollingEvent{Position: 1, Payload: json.RawMessage(`{"a":1}`)}
	large := pollingEvent{Position: 2, Payload: json.RawMessage(`"` + string(make([]byte, 500)) + `"`)}

	// Always keeps the first event even if it exceeds maxBytes.
	if got := trimPollingBatchByBytes([]pollingEvent{large, small}, 100); len(got) != 1 || got[0].Position != 2 {
		t.Fatalf("expected oversized first event to be kept alone, got %d items", len(got))
	}

	// Trims before exceeding maxBytes once at least one event is included.
	if got := trimPollingBatchByBytes([]pollingEvent{small, small, large}, 600); len(got) != 2 {
		t.Fatalf("expected 2 events under budget, got %d", len(got))
	}
}

func TestPollingRateLimiterIsolationAndBound(t *testing.T) {
	now := time.Date(2026, 12, 17, 12, 0, 0, 0, time.UTC)
	limiter := newPollingRateLimiter(2, time.Minute, 2)

	if ok, _ := limiter.allow("tenant-a:c1", now); !ok {
		t.Fatal("1st request for tenant-a should be allowed")
	}
	if ok, _ := limiter.allow("tenant-a:c1", now); !ok {
		t.Fatal("2nd request for tenant-a should be allowed")
	}
	if ok, retry := limiter.allow("tenant-a:c1", now); ok || retry <= 0 {
		t.Fatalf("3rd request for tenant-a should be limited, ok=%v retry=%v", ok, retry)
	}

	// Different consumer must remain unaffected.
	if ok, _ := limiter.allow("tenant-b:c2", now); !ok {
		t.Fatal("tenant-b should not be starved by tenant-a")
	}

	// At maxKeys=2, a 3rd active key is rejected until entries expire.
	if ok, _ := limiter.allow("tenant-c:c3", now); ok {
		t.Fatal("expected rejection when limiter is full with active keys")
	}

	afterWindow := now.Add(time.Minute)
	if ok, _ := limiter.allow("tenant-c:c3", afterWindow); !ok {
		t.Fatal("expected expired entries to be swept after window")
	}
}

type stubPollingStore struct {
	events []pollingEvent
}

func (s stubPollingStore) poll(_ context.Context, _ [32]byte, _ pollingTarget, _ int) ([]pollingEvent, error) {
	return s.events, nil
}

func (s stubPollingStore) acknowledgePoll(_ context.Context, _ [32]byte, _ pollingTarget, position int64) (int64, error) {
	return position, nil
}

func TestPollingRoutesEmptyPollRateLimit(t *testing.T) {
	token, err := generatePollingToken()
	if err != nil {
		t.Fatal(err)
	}
	const (
		proj = "11111111-1111-4111-8111-111111111111"
		dest = "22222222-2222-4222-8222-222222222222"
		cons = "33333333-3333-4333-8333-333333333333"
	)
	path := "/api/v2/polling/" + proj + "/" + dest + "/" + cons + "/poll/"
	handler := pollingRoutesWithLimiter(stubPollingStore{events: nil}, newPollingRateLimiter(1, time.Minute, 16))

	doPoll := func() *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(`{"limit":5}`))
		req.Header.Set("Authorization", "Bearer "+token.Token)
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		return rec
	}

	if rec := doPoll(); rec.Code != http.StatusOK {
		t.Fatalf("1st empty poll expected 200, got %d (%s)", rec.Code, rec.Body.String())
	}
	rec := doPoll()
	if rec.Code != http.StatusTooManyRequests {
		t.Fatalf("2nd empty poll expected 429, got %d (%s)", rec.Code, rec.Body.String())
	}
	if rec.Header().Get("Retry-After") == "" {
		t.Fatal("expected Retry-After header on 429")
	}

	// Non-empty polls must not be throttled by the empty-poll limiter.
	busy := pollingRoutesWithLimiter(
		stubPollingStore{events: []pollingEvent{{Position: 1, ID: "evt_1", Payload: json.RawMessage(`{}`)}}},
		newPollingRateLimiter(1, time.Minute, 16),
	)
	for i := 0; i < 3; i++ {
		req := httptest.NewRequest(http.MethodPost, path, strings.NewReader(`{"limit":5}`))
		req.Header.Set("Authorization", "Bearer "+token.Token)
		out := httptest.NewRecorder()
		busy.ServeHTTP(out, req)
		if out.Code != http.StatusOK {
			t.Fatalf("non-empty poll %d expected 200, got %d", i+1, out.Code)
		}
	}
}

func TestPollingResponseDoesNotEscapeHTML(t *testing.T) {
	token, err := generatePollingToken()
	if err != nil {
		t.Fatal(err)
	}
	const (
		proj = "11111111-1111-4111-8111-111111111111"
		dest = "22222222-2222-4222-8222-222222222222"
		cons = "33333333-3333-4333-8333-333333333333"
	)
	raw := `{"html":"<script>a&b>c</script>"}`
	handler := pollingRoutesWithLimiter(
		stubPollingStore{events: []pollingEvent{{Position: 1, ID: "evt_1", Payload: json.RawMessage(raw)}}},
		newPollingRateLimiter(10, time.Minute, 16),
	)
	req := httptest.NewRequest(http.MethodPost, "/api/v2/polling/"+proj+"/"+dest+"/"+cons+"/poll/", strings.NewReader(`{"limit":1}`))
	req.Header.Set("Authorization", "Bearer "+token.Token)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", rec.Code)
	}
	if !strings.Contains(rec.Body.String(), `<script>a&b>c</script>`) {
		t.Fatalf("expected unescaped HTML chars on wire, got %s", rec.Body.String())
	}
}

func TestPollingEncodedTypeBudget(t *testing.T) {
	event := pollingEvent{
		Position: 1, ID: "11111111-1111-4111-8111-111111111111",
		Type:    strings.Repeat(`"\`, 80),
		Payload: json.RawMessage(`{"pad":"` + strings.Repeat("x", 261860) + `"}`),
	}
	pair := []pollingEvent{event, event}
	wireSize := func(events []pollingEvent) int {
		rec := httptest.NewRecorder()
		writeJSONNoEscape(rec, http.StatusOK, map[string]any{"events": events})
		return rec.Body.Len()
	}
	if wireSize(pair) <= defaultMaxPollBatchBytes {
		t.Fatal("fixture must exceed the wire budget")
	}
	batch := trimPollingBatchByBytes(pair, defaultMaxPollBatchBytes)
	if len(batch) != 1 || wireSize(batch) > defaultMaxPollBatchBytes {
		t.Fatal("expected one event within the wire budget")
	}
}
