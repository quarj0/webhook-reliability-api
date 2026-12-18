package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"
)

func TestProjectAdmissionReaderBudget(t *testing.T) {
	for _, tc := range []struct {
		raw string
		enabled bool
		history, auth int32
		valid bool
	}{
		{"", false, 4, 0, true},
		{"0", true, 4, 0, true},
		{"1", true, 3, 1, true},
		{"2", true, 2, 2, true},
		{"3", true, 1, 3, true},
		{"2", false, 0, 0, false},
		{"4", true, 0, 0, false},
		{"-1", true, 0, 0, false},
		{"invalid", true, 0, 0, false},
	} {
		history, auth, err := admissionReaderBudget(tc.raw, tc.enabled)
		if (err == nil) != tc.valid || history != tc.history || auth != tc.auth {
			t.Fatalf("budget %q enabled=%v: history=%d auth=%d err=%v", tc.raw, tc.enabled, history, auth, err)
		}
	}
}

func TestProjectAdmissionAuthPoolExhaustionPreservesHistory(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	eventID := seedDelivery(t, ctx, postgresStore{pool}, owner)
	seedDelivery(t, ctx, postgresStore{pool}, other)

	historyMax, authMax, err := admissionReaderBudget("2", true)
	if err != nil {
		t.Fatal(err)
	}
	dsn := os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
	history := openPool(ctx, dsn, historyMax)
	defer history.Close()
	auth := openPool(ctx, dsn, authMax)
	defer auth.Close()
	first, err := auth.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer first.Release()
	second, err := auth.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer second.Release()
	// Occupy the full writer budget too. History must require neither pool.
	writer := openPool(ctx, dsn, 12)
	defer writer.Close()
	for range 12 {
		conn, err := writer.Acquire(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Release()
	}
	gate := newProjectAdmission(4, 32, (postgresStore{auth}).resolveAdmissionProject)
	blocked, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
	defer cancel()
	if _, err := gate.resolveShared(blocked, sha256.Sum256([]byte(owner.key)), admissionWriteScope); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("expected exhausted auth pool timeout, got %v", err)
	}

	handler := api{writes: newGroupedIntake(postgresStore{writer}), reads: postgresStore{history}, admission: gate, publicProjectAPI: true}.routes()
	request := func(key, path string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		out := httptest.NewRecorder()
		handler.ServeHTTP(out, req)
		return out
	}
	for _, tc := range []struct {
		key string
		want int
	}{
		{owner.key, 1},
		{other.key, 0},
	} {
		out := request(tc.key, "/api/v1/events/?q="+eventID)
		var page eventListPage
		if out.Code != 200 || json.Unmarshal(out.Body.Bytes(), &page) != nil || page.Count != int64(tc.want) {
			t.Fatalf("history scope or availability failed: status=%d count=%d want=%d", out.Code, page.Count, tc.want)
		}
	}
	for _, tenant := range []testTenant{owner, other} {
		out := request(tenant.key, "/api/v1/stats/")
		var stats eventStats
		if out.Code != 200 || json.Unmarshal(out.Body.Bytes(), &stats) != nil || stats.Project != tenant.project || stats.Events.Total != 1 {
			t.Fatalf("stats scope or availability failed: status=%d stats=%+v", out.Code, stats)
		}
	}
	if out := request("whrk_unknown", "/api/v1/events/"); out.Code != 401 {
		t.Fatalf("invalid credential received %d", out.Code)
	}
}
