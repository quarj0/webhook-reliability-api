package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestAPIReadinessRejectsLivenessWithoutDatabaseReadiness(t *testing.T) {
	for _, ready := range []bool{false, true} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("X-Hookstride-Data-Plane", "go")
			if r.URL.Path == "/health/" {
				w.WriteHeader(http.StatusOK)
			} else if r.URL.Path == "/ready/" && ready {
				w.WriteHeader(http.StatusOK)
			} else {
				w.WriteHeader(http.StatusServiceUnavailable)
			}
		}))
		err := checkAPIReadiness(server.Client(), server.URL)
		server.Close()
		if (err == nil) != ready {
			t.Fatalf("unexpected readiness: %v", err)
		}
	}
}
