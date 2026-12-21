package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"testing"
)

// The curated public reference must name mounted v2 routes, not the similarly
// named private v1 dashboard handlers. Unauthenticated requests never reach
// event mutations; this test requires neither a real API key nor a database.
func TestPublicDocsCatalogMatchesMountedV2(t *testing.T) {
	data, err := os.ReadFile("../apps/webhooks/docs_catalog.json")
	if err != nil {
		t.Fatal(err)
	}
	var document struct {
		Version   string `json:"version"`
		Endpoints []struct {
			Method string `json:"method"`
			Path   string `json:"path"`
			Auth   string `json:"auth"`
		} `json:"endpoints"`
	}
	if err := json.Unmarshal(data, &document); err != nil || document.Version != "v2" {
		t.Fatal("invalid canonical documentation catalog", err)
	}
	routes := (api{publicV2API: true}).routes()
	placeholder := regexp.MustCompile(`\{[^}]+\}`)
	checked := 0
	for _, endpoint := range document.Endpoints {
		if strings.HasPrefix(endpoint.Path, "/control/v2/") {
			continue // independently checked by Django URL resolver regression
		}
		if !strings.HasPrefix(endpoint.Path, "/api/v2/") {
			t.Fatalf("noncanonical public Go documentation path: %s", endpoint.Path)
		}
		path := placeholder.ReplaceAllString(endpoint.Path, "00000000-0000-4000-8000-000000000001")
		want := http.StatusUnauthorized
		if endpoint.Auth == "none" && (path == "/api/v2/health/" || path == "/api/v2/sources/catalog/") {
			want = http.StatusOK
		} else if endpoint.Auth != "project" {
			t.Fatalf("unexpected credential family %s", endpoint.Auth)
		}
		rr := httptest.NewRecorder()
		routes.ServeHTTP(rr, httptest.NewRequest(endpoint.Method, path, nil))
		if rr.Code != want || rr.Header().Get("X-Hookstride-Data-Plane") != "go" {
			t.Errorf("%s %s returned %d, want %d with Go header", endpoint.Method, path, rr.Code, want)
		}
		checked++
	}
	if checked < 8 {
		t.Fatalf("only %d documented Go operations checked", checked)
	}
}
