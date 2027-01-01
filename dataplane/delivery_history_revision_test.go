package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"
)

type revisionTestReader struct {
	ingressStore
	calls int
}

func (s *revisionTestReader) list(_ context.Context, _ [32]byte, opts eventListOptions) (eventListPage, error) {
	s.calls++
	if !opts.export || opts.limit != 25 || opts.offset != 0 {
		return eventListPage{}, errAuthorization
	}
	return eventListPage{Results: json.RawMessage("[]")}, nil
}

type revisionTestObservation struct {
	productionDashboardV3Reader
	err error
}

func (s revisionTestObservation) dashboardObservation(context.Context, [32]byte, string, string, []string, bool) (json.RawMessage, error) {
	return nil, s.err
}

func TestDeliveryHistoryRevisionFallsBackOnlyWhenProfileUnavailable(t *testing.T) {
	const project = "11000000-0000-4000-8000-000000000001"
	for _, tc := range []struct {
		err   error
		calls int
		code  int
	}{
		{errObservationProfileUnavailable, 1, 200},
		{errAuthorization, 0, 401},
		{context.DeadlineExceeded, 0, 503},
	} {
		reads := &revisionTestReader{}
		handler := api{reads: reads, dashboardV3: revisionTestObservation{err: tc.err}}.routes()
		r := httptest.NewRequest("GET", "/internal/v2/history/delivery-history-revision/", nil)
		r.Header.Set("Authorization", "Bearer whdr_"+strings.Repeat("ab", 32))
		r.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != tc.code || reads.calls != tc.calls {
			t.Errorf("%v: HTTP %d, fallback calls %d", tc.err, w.Code, reads.calls)
		}
	}
}

func TestDeliveryHistoryRevisionWithoutObservationProfile(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	token := "whdr_" + strings.Repeat("ab", 32)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	const path = "/internal/v2/history/delivery-history-revision/"
	handler := api{reads: store, publicV2API: true}.routes()
	request := func(route, project, key string) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest("GET", route, nil)
		r.Header.Set("Authorization", "Bearer "+key)
		r.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w
	}
	revision := func() string {
		t.Helper()
		result := request(path, owner.project, token)
		var body map[string]string
		if result.Code != 200 || result.Header().Get("X-Hookstride-Private-History-V2") != "1" ||
			json.Unmarshal(result.Body.Bytes(), &body) != nil || len(body) != 2 ||
			body["project"] != owner.project || len(body["revision"]) != 64 {
			t.Fatalf("bad revision response: %d %s", result.Code, result.Body.String())
		}
		return body["revision"]
	}
	first := revision()
	seedDelivery(t, ctx, store, other)
	if revision() != first {
		t.Fatal("foreign delivery changed the revision")
	}
	id := seedDelivery(t, ctx, store, owner)
	queued := revision()
	if queued == first {
		t.Fatal("acceptance did not change the revision")
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET status='failed' WHERE id=$1::uuid", id); err != nil {
		t.Fatal(err)
	}
	if revision() == queued {
		t.Fatal("delivery status did not change the revision")
	}
	if request(path, other.project, token).Code == 200 || request(path, owner.project, owner.key).Code == 200 ||
		request("/api/v2/delivery-history-revision/", owner.project, token).Code == 200 {
		t.Fatal("accepted a foreign, public or delivery key request")
	}
	if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.dashboard_read_keys WHERE project_id=$1::uuid", owner.project); err != nil {
		t.Fatal(err)
	}
	if request(path, owner.project, token).Code == 200 {
		t.Fatal("accepted a revoked dashboard key")
	}
}
