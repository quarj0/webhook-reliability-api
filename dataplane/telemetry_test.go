package main

import (
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

func TestIntakeDurationReportedOnResponse(t *testing.T) {
	handler := intakeTiming(func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusCreated, map[string]string{"id": "sample"})
	})
	result := httptest.NewRecorder()
	handler.ServeHTTP(result, httptest.NewRequest("POST", "/api/v1/events/", nil))

	metric := result.Result().Header.Get("Server-Timing")
	value, found := strings.CutPrefix(metric, "hookstride_intake;dur=")
	ms, err := strconv.ParseFloat(value, 64)
	if !found || err != nil || ms < 0 || result.Code != http.StatusCreated {
		t.Fatalf("status=%d timing=%q", result.Code, metric)
	}
}
