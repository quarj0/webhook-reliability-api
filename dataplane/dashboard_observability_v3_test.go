package main

import (
	"context"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"
)

type observationFixture struct {
	productionDashboardV3Reader
	project string
	calls   int
}

func (f *observationFixture) dashboardObservation(_ context.Context, _ [32]byte, project, kind string, args []string, recovery bool) (json.RawMessage, error) {
	f.calls++
	if kind == "source-state" && len(args) == 1 && !recovery {
		return json.Marshal(map[string]string{"project": f.project, "source": args[0]})
	}
	return json.Marshal(map[string]string{"project": f.project})
}
func TestObservationRoutesPrivate(t *testing.T) {
	const project = "11000000-0000-4000-8000-000000000001"
	const root = "/internal/v2/history/"
	f := &observationFixture{project: project}
	handler := api{dashboardV3: f, publicV2API: true}.routes()
	hit := func(path string, duplicate bool) int {
		req := httptest.NewRequest("GET", path, nil)
		req.Header.Set("Authorization", "Bearer whdr_"+strings.Repeat("ab", 32))
		req.Header.Set("X-Hookstride-Project", project)
		if duplicate {
			req.Header.Add("X-Hookstride-Project", project)
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code == 200 && w.Header().Get("X-Hookstride-Private-History-V2") != "1" {
			t.Fatal("missing private marker")
		}
		return w.Code
	}
	for _, path := range []string{"delivery-throughput/?window=24h", "delivery-history-revision/", "destinations/observability/?recovery=0&destination=" + project} {
		if code := hit(root+path, false); code != 200 {
			t.Fatalf("%s returned %d", path, code)
		}
		if hit(root+path, true) == 200 || hit("/api/v2/"+path, false) == 200 {
			t.Fatal("ambiguous identity or public route")
		}
	}
	for _, path := range []string{"delivery-throughput/?window=361d", "delivery-throughput/?window=7d&window=1h", "delivery-history-revision/?project=x", "destinations/observability/?recovery=1&destination=" + project + "&destination=" + project} {
		if hit(root+path, false) != 400 {
			t.Fatalf("unexpected filters accepted: %s", path)
		}
	}
	if f.calls != 3 {
		t.Fatalf("unexpected store calls %d", f.calls)
	}
	f.project = "11000000-0000-4000-8000-000000000002"
	if hit(root+"delivery-history-revision/", false) == 200 {
		t.Fatal("foreign response accepted")
	}
}

func TestPrivateSourceReceipt(t *testing.T) {
	const project = "11000000-0000-4000-8000-000000000001"
	const path = "inbound-sources/11000000-0000-4000-8000-000000000002/state/"
	f := &observationFixture{project: project}
	handler := api{dashboardV3: f, publicV2API: true}.routes()
	for _, tc := range []struct {
		path string
		ok   bool
	}{
		{"/internal/v2/history/" + path, true},
		{"/internal/v2/history/" + path + "?project=" + project, false},
		{"/internal/v2/history/inbound-sources/bad/state/", false},
		{"/api/v2/" + path, false},
	} {
		r := httptest.NewRequest("GET", tc.path, nil)
		r.Header.Set("Authorization", "Bearer whdr_"+strings.Repeat("ab", 32))
		r.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if (w.Code == 200) != tc.ok {
			t.Fatalf("%s returned %d", tc.path, w.Code)
		}
	}
	if f.calls != 1 {
		t.Fatal("unexpected private reads")
	}
}
