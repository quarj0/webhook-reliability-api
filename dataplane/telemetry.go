package main

import (
	"net/http"
	"strconv"
	"time"
)

// intakeTiming measures server time up to response headers. The Go intake
// request never makes a request to the destination receiver.
func intakeTiming(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		next(timedIntakeResponse{ResponseWriter: w, started: time.Now()}, r)
	}
}

type timedIntakeResponse struct {
	http.ResponseWriter
	started time.Time
}

func (w timedIntakeResponse) Unwrap() http.ResponseWriter { return w.ResponseWriter }

func (w timedIntakeResponse) WriteHeader(status int) {
	ms := float64(time.Since(w.started)) / float64(time.Millisecond)
	w.Header().Add("Server-Timing", "hookstride_intake;dur="+strconv.FormatFloat(ms, 'f', 3, 64))
	w.ResponseWriter.WriteHeader(status)
}
