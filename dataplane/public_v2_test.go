package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestPublicV2RouteBoundary(t *testing.T) {
	const id = "11111111-1111-1111-1111-111111111111"
	request := func(handler http.Handler, method, path, token string) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(method, path, nil)
		if token != "" {
			r.Header.Set("Authorization", "Bearer "+token)
			r.Header.Set("X-Hookstride-Project", id)
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Header().Get("X-Hookstride-Data-Plane") != "go" {
			t.Fatal("response lost runtime identity")
		}
		return w
	}
	disabled := (api{}).routes()
	enabled := (api{publicV2API: true}).routes()
	for _, route := range []struct{ method, path string }{
		{"POST", "/api/v2/events/"},
		{"POST", "/api/v2/events/fanout/"},
		{"POST", "/api/v2/events/" + id + "/replay/"},
		{"POST", "/api/v2/events/bulk-replay/"},
		{"GET", "/api/v2/events/dead-letter/"},
		{"GET", "/api/v2/events/"},
		{"GET", "/api/v2/events/" + id + "/"},
		{"GET", "/api/v2/stats/"},
		{"GET", "/api/v2/delivery-metrics/"},
	} {
		if got := request(disabled, route.method, route.path, "").Code; got != 404 {
			t.Fatalf("disabled v2 %s %s returned %d", route.method, route.path, got)
		}
		for _, token := range []string{"", "whdr_" + strings.Repeat("a", 64)} {
			if got := request(enabled, route.method, route.path, token).Code; got != 401 {
				t.Fatalf("v2 %s %s accepted non-project authorization: %d", route.method, route.path, got)
			}
		}
	}
	for _, path := range []string{
		"/api/v2/events/export/", "/api/v2/delivery-preview/", "/api/v2/recovery-notices/",
		"/api/v2/destinations/" + id + "/health/", "/ingest/v2/register-reference/",
	} {
		// The dynamic event detail matcher may reject a non-UUID via auth
		// or 404, but no private dashboard endpoint may be reachable.
		w := request(enabled, "GET", path, "whdr_"+strings.Repeat("a", 64))
		if w.Code != 404 && w.Code != 401 {
			t.Fatalf("unexpected private route exposure %s: %d", path, w.Code)
		}
	}
	if w := request(enabled, "GET", "/api/v2/health/", ""); w.Code != 200 || !strings.Contains(w.Body.String(), "\"api_version\":\"v2\"") {
		t.Fatalf("v2 health failed: %d %s", w.Code, w.Body.String())
	}
	if w := request(disabled, "GET", "/api/v1/sources/catalog/", ""); w.Code != 200 || !strings.Contains(w.Body.String(), "\"sources\"") {
		t.Fatalf("v1 source catalog failed: %d %s", w.Code, w.Body.String())
	}
	if got := request(disabled, "GET", "/api/v2/sources/catalog/", "").Code; got != 404 {
		t.Fatalf("disabled v2 source catalog returned %d", got)
	}
	if w := request(enabled, "GET", "/api/v2/sources/catalog/", ""); w.Code != 200 || !strings.Contains(w.Body.String(), "\"sources\"") {
		t.Fatalf("v2 source catalog failed: %d %s", w.Code, w.Body.String())
	}
}
