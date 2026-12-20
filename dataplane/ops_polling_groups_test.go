package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type opsPollingReaderFixture struct {
	project, destination, after string
	calls                       int
}

func (f *opsPollingReaderFixture) readOpsPollingGroups(
	_ context.Context, _ [32]byte, project, destination, after string,
) (opsPollingGroupPage, error) {
	f.calls++
	f.project, f.destination, f.after = project, destination, after
	return opsPollingGroupPage{Version: 1, Project: project, Destination: &destination,
		Groups: []opsPollingGroup{}}, nil
}

func TestOpsPollingRouteIsPrivateAndBounded(t *testing.T) {
	const project = "b906df9b-431e-4691-ae44-8942054ba7d2"
	const destination = "a806df9b-431e-4691-ae44-8942054ba7d2"
	store := &opsPollingReaderFixture{}
	handler := (api{opsPollingReader: store, publicV2API: true, publicProjectAPI: true}).routes()
	path := "/api/v1/ops/polling/destinations/" + destination + "/groups/"
	token := "whdr_" + strings.Repeat("0", 64)
	request := func(path, token string) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(http.MethodGet, path, nil)
		r.Header.Set("X-Hookstride-Project", project)
		r.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w
	}

	for _, alias := range []string{"/go"+path, strings.Replace(path, "/v1/", "/v2/", 1)} {
		if got := request(alias, token); got.Code != http.StatusNotFound {
			t.Fatalf("unexpected public route %s: %d", alias, got.Code)
		}
	}
	if got := request(path, "whrk_"+strings.Repeat("0", 64)); got.Code != http.StatusUnauthorized {
		t.Fatalf("ordinary project credential reached private route: %d", got.Code)
	}
	for _, search := range []string{"?after=", "?after=nope", "?after=%ZZ", "?after="+project+"&after="+project} {
		if got := request(path+search, token); got.Code != http.StatusBadRequest {
			t.Fatalf("invalid cursor accepted: %d", got.Code)
		}
	}
	publicHandler := (api{opsPollingReader: store, publicManagedIngress: true}).routes()
	publicResponse := httptest.NewRecorder()
	publicReq := httptest.NewRequest(http.MethodGet, path, nil)
	publicReq.Header.Set("X-Hookstride-Project", project)
	publicReq.Header.Set("Authorization", "Bearer "+token)
	publicHandler.ServeHTTP(publicResponse, publicReq)
	if publicResponse.Code != http.StatusNotFound {
		t.Fatalf("unexpected polling route on public ingress: %d", publicResponse.Code)
	}
	if store.calls != 0 {
		t.Fatalf("invalid requests reached store: %d", store.calls)
	}
	got := request(path+"?after="+project, token)
	if got.Code != http.StatusOK || got.Header().Get("Cache-Control") != "no-store" ||
		store.calls != 1 || store.project != project || store.destination != destination ||
		store.after != project || !strings.Contains(got.Body.String(), `"contractVersion":1`) {
		t.Fatalf("unexpected response: %d %s %s", got.Code, got.Header().Get("Cache-Control"), got.Body.String())
	}
}
