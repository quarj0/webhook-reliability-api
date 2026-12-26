package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestCompleteLegacyV1RouteRetirement(t *testing.T) {
	const id = "11111111-1111-1111-1111-111111111111"
	authorize := func(context.Context, [32]byte, string) (bool, error) { return false, nil }
	preview := func(context.Context, [32]byte, string) error { return errAuthorization }
	replay := func(context.Context, [32]byte, dashboardReplayScope, bool) (string, error) {
		return "", errAuthorization
	}
	runtime := api{
		publicV2API: true, publicProjectAPI: true, publicManagedIngress: true,
		managedSources: &managedInboundSources{}, admission: &projectAdmission{},
		scopedKeyCapability: authorize, scopedResourceCapability: authorize,
		scopedProjectCapability: authorize, previewAuthorization: preview,
		dashboardReplayAuthorization: replay,
		inboundVolumeReader:          postgresStore{},
		retireLegacyV1:               true,
	}.routes()
	request := func(method, path string) *httptest.ResponseRecorder {
		w := httptest.NewRecorder()
		runtime.ServeHTTP(w, httptest.NewRequest(method, path, nil))
		return w
	}
	legacy := []struct{ method, path string }{
		{"GET", "/api/v1/sources/catalog/"},
		{"POST", "/api/v1/events/"}, {"POST", "/api/v1/events/fanout/"},
		{"POST", "/api/v1/events/" + id + "/replay/"}, {"POST", "/api/v1/events/bulk-replay/"},
		{"GET", "/api/v1/events/dead-letter/"}, {"GET", "/api/v1/events/"},
		{"GET", "/api/v1/events/" + id + "/"}, {"GET", "/api/v1/stats/"},
		{"GET", "/api/v1/delivery-metrics/"}, {"GET", "/api/v1/events/export/"},
		{"GET", "/api/v1/inbound-source-volume/"}, {"GET", "/api/v1/delivery-throughput/"},
		{"GET", "/api/v1/delivery-history-revision/"}, {"GET", "/api/v1/delivery-security/"},
		{"GET", "/api/v1/destinations/observability/"},
		{"GET", "/api/v1/inbound-sources/" + id + "/state/"},
		{"GET", "/api/v1/destinations/" + id + "/health/"},
		{"GET", "/api/v1/recovery-notices/"},
		{"GET", "/api/v1/scoped-event-key-capability/"},
		{"GET", "/api/v1/scoped-resource-key-capability/"},
		{"GET", "/api/v1/scoped-project-key-capability/"},
		{"GET", "/api/v1/delivery-preview/"}, {"POST", "/api/v1/delivery-preview/"},
		{"POST", "/api/v1/inbound-sources/" + id + "/routing-preview/"},
		{"GET", "/api/v1/dashboard/replay-capability/"},
		{"POST", "/api/v1/dashboard/replay/"}, {"POST", "/api/v1/dashboard/bulk-replay/"},
		{"POST", "/ingest/v1/" + id + "/"},
	}
	for _, route := range legacy {
		for _, prefix := range []string{"", "/go"} {
			w := request(route.method, prefix+route.path)
			if w.Code != http.StatusNotFound || w.Header().Get("Location") != "" {
				t.Fatalf("legacy route %s %s: %d", route.method, prefix+route.path, w.Code)
			}
		}
	}
	for _, path := range []string{"/api/v2/health/", "/api/v2/sources/catalog/"} {
		if w := request("GET", path); w.Code != 200 {
			t.Fatalf("canonical %s: %d", path, w.Code)
		}
	}
	if w := request("POST", "/api/v2/events/"); w.Code != 401 {
		t.Fatalf("canonical auth: %d", w.Code)
	}
	if w := request("GET", "/internal/v2/scoped-key-capabilities/project/"); w.Header().Get("X-Hookstride-Private-Scoped-Key-V2") != "1" || w.Code != 401 {
		t.Fatalf("private scoped authority: %d", w.Code)
	}
	if w := request("GET", "/internal/v2/dashboard-replay/capability/"); w.Header().Get(privateReplayV2Marker) != "1" || w.Code != 401 {
		t.Fatalf("private replay authority: %d", w.Code)
	}
	// Even invalid source input traverses the canonical managed ingress
	// handler (identified by its marker) without invoking a store or accepting it.
	if w := request("POST", "/ingest/v2/not-a-uuid/"); w.Header().Get("X-Hookstride-Managed-Ingress") != "1" || w.Code != 404 {
		t.Fatalf("managed canonical ingress: %d", w.Code)
	}
}

func TestLegacyRetirementStrictCompatibilitySetting(t *testing.T) {
	if off, err := legacyWebhookRetirement("", false); off || err != nil {
		t.Fatal("unset compatibility changed")
	}
	for _, v := range []string{"0", "false", " no ", "OFF"} {
		if off, err := legacyWebhookRetirement(v, true); !off || err != nil {
			t.Fatalf("failed retirement: %s", v)
		}
	}
	for _, v := range []string{"1", "true", "yes", "on"} {
		if off, err := legacyWebhookRetirement(v, true); off || err != nil {
			t.Fatalf("unexpected retirement: %s", v)
		}
	}
	for _, v := range []string{"", "typo", "2"} {
		if _, err := legacyWebhookRetirement(v, true); err == nil {
			t.Fatalf("invalid setting accepted: %q", v)
		}
	}
}

func TestRetiredV1DoesNotLoseCanonicalAcceptanceOrMeterTwice(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 1)
	foreign := seedTenant(t, ctx, pool, 1)
	server := httptest.NewServer(api{writes: store, reads: store, publicV2API: true, publicProjectAPI: true, retireLegacyV1: true}.routes())
	defer server.Close()
	body, err := json.Marshal(delivery{owner.endpoints[0], "task.updated", json.RawMessage(`{"sample":true}`)})
	if err != nil {
		t.Fatal(err)
	}
	submit := func(path, token, key string, want int) newEventRecord {
		t.Helper()
		status, raw, err := call(server.Client(), server.URL, http.MethodPost, path, token, key, body)
		if err != nil || status != want {
			t.Fatalf("%s: %d want %d: %v (%s)", path, status, want, err, raw)
		}
		var result newEventRecord
		if want == 200 || want == 201 {
			if err := json.Unmarshal(raw, &result); err != nil || result.ID == "" {
				t.Fatalf("invalid receipt: %s", raw)
			}
		}
		return result
	}
	submit("/api/v1/events/", owner.key, "retired-request", 404)
	submit("/go/api/v1/events/", owner.key, "retired-request", 404)
	submit("/api/v2/events/", foreign.key, "cross-tenant", 400)
	first := submit("/api/v2/events/", owner.key, "canonical", 201)
	duplicate := submit("/api/v2/events/", owner.key, "canonical", 200)
	if first.ID != duplicate.ID {
		t.Fatal("canonical retry was not idempotent")
	}
	var events, receipts int
	if err := pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
        (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1)`, owner.project).Scan(&events, &receipts); err != nil || events != 1 || receipts != 1 {
		t.Fatalf("retired aliases or canonical retry accepted more work: %d %d %v", events, receipts, err)
	}
}
