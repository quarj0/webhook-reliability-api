package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestPollingRouteCapabilityFence(t *testing.T) {
	id := "b906df9b-431e-4691-ae44-8942054ba7d2"
	path := "/api/v2/polling/" + id + "/" + id + "/" + id + "/poll/"
	token := "whpc_" + strings.Repeat("0", 64)
	request := func(h http.Handler, method, path, body string) *httptest.ResponseRecorder {
		r := httptest.NewRequest(method, path, strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer "+token)
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, r)
		return rec
	}
	unconfigured := (api{publicV2API: true}).routes()
	if rec := request(unconfigured, http.MethodPost, path, "{}"); rec.Code != 404 {
		t.Fatal("unconfigured polling route exposed")
	}
	if rec := request(unconfigured, http.MethodGet, "/api/v2/health/", ""); rec.Header().Get("X-Hookstride-Polling-Stream") != "" {
		t.Fatal("unconfigured polling capability advertised")
	}
	store := &pollingHTTPFixture{}
	polling := &pollingEndpoint{store: store, check: func(context.Context) bool { return false }}
	unready := (api{publicV2API: true, polling: polling}).routes()
	if rec := request(unready, http.MethodPost, path, "{}"); rec.Code != 503 || store.calls != 0 {
		t.Fatal("unready polling store used")
	}
	if rec := request(unready, http.MethodGet, "/api/v2/health/", ""); rec.Code != 200 || rec.Header().Get("X-Hookstride-Polling-Stream") != "" {
		t.Fatal("optional unready polling affected primary health or advertised capability")
	}
	ready := &pollingEndpoint{store: store, check: func(context.Context) bool { return true }}
	enabled := (api{publicV2API: true, polling: ready}).routes()
	if rec := request(enabled, http.MethodGet, "/api/v2/health/", ""); rec.Header().Get("X-Hookstride-Polling-Stream") != "whpc-v1" {
		t.Fatal("verified polling capability unavailable")
	}
	if rec := request(enabled, http.MethodPost, path, "{}"); rec.Code != 200 || store.calls != 1 {
		t.Fatal("verified polling request failed")
	}
	legacy := (api{publicV2API: false, polling: ready}).routes()
	if rec := request(legacy, http.MethodPost, path, "{}"); rec.Code != 404 {
		t.Fatal("polling mounted in legacy runtime")
	}
}
