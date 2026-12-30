package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httptrace"
	"testing"
	"time"
)

func TestReceiverBodyBudget(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/stall" {
			w.Header().Set("Retry-After", "30")
			w.WriteHeader(429)
			w.(http.Flusher).Flush()
			<-r.Context().Done()
			return
		}
		io.WriteString(w, "ok")
	}))
	defer srv.Close()
	for i, path := range []string{"/", "/", "/stall"} {
		ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
		defer cancel()
		req, _ := http.NewRequestWithContext(httptrace.WithClientTrace(ctx, &httptrace.ClientTrace{GotConn: func(c httptrace.GotConnInfo) {
			if i == 1 && !c.Reused {
				t.Error("lost keepalive")
			}
		}}), "GET", srv.URL+path, nil)
		resp, err := srv.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		start := time.Now()
		finishReceiverBody(resp, cancel)
		if path == "/stall" && (time.Since(start) > time.Second || resp.StatusCode != 429 || resp.Header.Get("Retry-After") != "30") {
			t.Fatal("stalled body exceeded budget or lost retry status")
		}
	}
}
