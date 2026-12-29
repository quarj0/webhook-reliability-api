package main

import (
	"context"
	"fmt"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

func TestWorkspaceRatePostgres(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	s := postgresStore{pool}
	a, b, c := seedTenant(t, ctx, pool, 2000), seedTenant(t, ctx, pool, 2000), seedTenant(t, ctx, pool, 2000)
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("UPDATE hookstride_data.projects SET environment='production',active=true,event_rate_generation=config_generation,config_expires_at=now()+interval '5 minutes' WHERE id IN ($1,$2,$3)", a.project, b.project, c.project)
	exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES ($1,$1),($2,$1),($3,$3)", a.project, b.project, c.project)
	if _, err := s.takeWorkspaceEvents(ctx, a.project, 1); err == nil {
		t.Fatal("missing policy admitted")
	}
	exec("INSERT INTO hookstride_data.workspace_event_rates(workspace_id,events_per_second) VALUES($1,10),($2,50)", a.project, c.project)
	var accepted atomic.Int32
	var group sync.WaitGroup
	for i := range 10 {
		group.Add(1)
		go func() {
			defer group.Done()
			project := []string{a.project, b.project}[i%2]
			delay, err := s.takeWorkspaceEvents(ctx, project, 25)
			if err != nil {
				t.Error(err)
			} else if delay == 0 {
				accepted.Add(1)
			}
		}()
	}
	group.Wait()
	if accepted.Load() != 2 {
		t.Fatalf("shared burst allowed %d batches", accepted.Load())
	}
	if delay, err := s.takeWorkspaceEvents(ctx, c.project, 25); err != nil || delay != 0 {
		t.Fatal("foreign workspace throttled", delay, err)
	}
	for _, rate := range []int{10, 50, 100, 200} {
		exec("UPDATE hookstride_data.workspace_event_rates SET events_per_second=$2,next_at='-infinity' WHERE workspace_id=$1", a.project, rate)
		for range rate / 5 {
			if d, err := s.takeWorkspaceEvents(ctx, a.project, 25); err != nil || d != 0 {
				t.Fatal(rate, d, err)
			}
		}
		if d, err := s.takeWorkspaceEvents(ctx, b.project, 25); err != nil || d <= 0 {
			t.Fatal("burst exceeded", rate, d, err)
		}
	}
	exec("UPDATE hookstride_data.projects SET config_generation=config_generation+1 WHERE id=$1", a.project)
	if _, err := s.takeWorkspaceEvents(ctx, a.project, 1); err == nil {
		t.Fatal("legacy refresh retained stale capacity")
	}
	exec("UPDATE hookstride_data.projects SET event_rate_generation=config_generation WHERE id=$1", a.project)
	if _, err := s.takeWorkspaceEvents(ctx, a.project, 1); err != nil {
		t.Fatal(err)
	}
	exec("UPDATE hookstride_data.projects SET config_expires_at=now()-interval '1 second' WHERE id=$1", a.project)
	if _, err := s.takeWorkspaceEvents(ctx, a.project, 1); err == nil {
		t.Fatal("stale configuration admitted")
	}
}

func TestWorkspaceRateFanout(t *testing.T) {
	gate := newProjectAdmission(1, 1, func(context.Context, [32]byte, string) (string, error) { return "verified", nil })
	gate.eventRate = func(_ context.Context, p string, n int) (int, error) {
		if p != "verified" || n != 2 {
			t.Fatal(p, n)
		}
		return 2, nil
	}
	h := api{publicV2API: true, publicProjectAPI: true, admission: gate}.routes()
	for _, version := range []string{"v1", "v2"} {
		body := `{"endpoints":["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222222222222"],"event_type":"qa.test","payload":{}}`
		r := httptest.NewRequest("POST", fmt.Sprintf("/api/%s/events/fanout/", version), strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer whrk_fixture_key")
		r.Header.Set("Idempotency-Key", "fixture")
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != 429 || w.Header().Get("Retry-After") != "2" {
			t.Fatal(w.Code, w.Body.String())
		}
	}
}

func TestWorkspaceRateNoAdmissionOnFailure(t *testing.T) {
	var counts intakeRejectionCounters
	calls := 0
	gate := newProjectAdmission(1, 1, func(_ context.Context, _ [32]byte, _ string) (string, error) { return "verified", nil })
	gate.eventRate = func(_ context.Context, p string, n int) (int, error) {
		calls++
		if n != 1 || p != "verified" {
			t.Fatal(n, p)
		}
		return 0, context.DeadlineExceeded
	}
	h := api{publicV2API: true, publicProjectAPI: true, admission: gate, intakeDiagnostics: &counts}.routes()
	for _, status := range []int{401, 503} {
		r := httptest.NewRequest("POST", "/api/v2/events/", strings.NewReader(`{"endpoint":"11111111-1111-4111-8111-111111111111","event_type":"qa.test","payload":{}}`))
		if status == 503 {
			r.Header.Set("Authorization", "Bearer whrk_test_key")
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != status {
			t.Fatal(w.Code, w.Body.String())
		}
	}
	if calls != 1 || counts.snapshot() != "503_rate_check_unconfirmed=1" {
		t.Fatal("unexpected accounting", calls)
	}
}
