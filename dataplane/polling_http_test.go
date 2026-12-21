package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

type pollingHTTPFixture struct {
	calls int
	err   error
}

func (s *pollingHTTPFixture) poll(_ context.Context, _ [32]byte, _ pollingTarget, limit int) ([]pollingEvent, error) {
	s.calls++
	if s.err != nil {
		return nil, s.err
	}
	return []pollingEvent{{Position: 9007199254740993, ID: "fixture", Payload: json.RawMessage(`{}`)}}, nil
}

func (s *pollingHTTPFixture) acknowledgePoll(_ context.Context, _ [32]byte, _ pollingTarget, position int64) (int64, error) {
	s.calls++
	return position, s.err
}

func TestPollingHTTPContract(t *testing.T) {
	const id = "b906df9b-431e-4691-ae44-8942054ba7d2"
	root := "/api/v2/polling/" + id + "/" + id + "/" + id + "/"
	// Syntactically valid but deliberately non-secret fixture, never provisioned.
	token := pollingTokenPrefix + strings.Repeat("0", 64)
	store := &pollingHTTPFixture{}
	handler := pollingRoutes(store)
	request := func(path, credential, body string) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(http.MethodPost, root+path+"/", strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer "+credential)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		return w
	}
	for _, credential := range []string{"whrk_fixture", "whdr_"+strings.Repeat("0", 64), token+"x"} {
		if got := request("poll", credential, "{}"); got.Code != http.StatusUnauthorized {
			t.Fatalf("unrelated credential status=%d", got.Code)
		}
	}
	for _, body := range []string{`{"limit":0}`, `{"limit":11}`, `{"limit":1,"other":true}`, "{} {}", strings.Repeat(" ", 1025)+"{}"} {
		if got := request("poll", token, body); got.Code != http.StatusBadRequest {
			t.Fatalf("invalid batch status=%d", got.Code)
		}
	}
	for _, body := range []string{`{"position":1}`, `{"position":"-1"}`, `{"position":"01"}`, `{}`} {
		if got := request("ack", token, body); got.Code != http.StatusBadRequest {
			t.Fatalf("invalid ack status=%d", got.Code)
		}
	}
	if store.calls != 0 {
		t.Fatalf("invalid requests reached store %d times", store.calls)
	}
	got := request("poll", token, "{}")
	if got.Code != http.StatusOK || !strings.Contains(got.Body.String(), `"position":"9007199254740993"`) ||
		got.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("poll response=%d %s", got.Code, got.Body)
	}
	got = request("ack", token, `{"position":"9007199254740993"}`)
	if got.Code != http.StatusOK || !strings.Contains(got.Body.String(), `"acknowledged_position":"9007199254740993"`) {
		t.Fatalf("ack response=%d %s", got.Code, got.Body)
	}
	for code, status := range map[string]int{"HSP03": 401, "HSP01": 409, "HSP02": 409, "XX000": 503} {
		store.err = &pgconn.PgError{Code: code, Message: "internal database information"}
		got := request("poll", token, "{}")
		if got.Code != status || strings.Contains(got.Body.String(), "internal database information") {
			t.Fatalf("error %s mapped to %d %s", code, got.Code, got.Body)
		}
	}
	r := httptest.NewRequest(http.MethodPost, root+"poll/", strings.NewReader("{}"))
	r.Header.Add("Authorization", "Bearer "+token)
	r.Header.Add("Authorization", "Bearer "+token)
	if _, ok := pollingKeyDigest(r); ok {
		t.Fatal("ambiguous credentials accepted")
	}
	if _, ok := keyDigest(r); ok {
		t.Fatal("polling credential accepted as a project API key")
	}
	if _, ok := historyKeyDigest(r); ok {
		t.Fatal("polling credential accepted as a history key")
	}
}
