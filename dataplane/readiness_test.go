package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestAPIReadinessSeparatesDependencyFailureFromLiveness(t *testing.T) {
	for _, tc := range []struct {
		name string
		probe func(context.Context) error
		want int
	}{
		{"missing", nil, 503},
		{"database unavailable", func(context.Context) error { return errors.New("private database details") }, 503},
		{"healthy", func(context.Context) error { return nil }, 200},
	} {
		t.Run(tc.name, func(t *testing.T) {
			handler := api{ready: tc.probe}.routes()
			for path, want := range map[string]int{"/health/": 200, "/ready/": tc.want} {
				w := httptest.NewRecorder()
				handler.ServeHTTP(w, httptest.NewRequest(http.MethodGet, path, nil))
				if w.Code != want {
					t.Fatalf("%s: got %d want %d", path, w.Code, want)
				}
			}
		})
	}
}
