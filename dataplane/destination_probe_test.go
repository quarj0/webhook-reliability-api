package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type probeTransport func(*http.Request) (*http.Response, error)

func (f probeTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestDestinationProbeRequiresTheConfiguredProjectAndKey(t *testing.T) {
	project := "00000000-0000-0000-0000-000000000001"
	token := "whdr_" + strings.Repeat("a", 64)
	requests := 0
	client := &http.Client{Transport: probeTransport(func(r *http.Request) (*http.Response, error) {
		requests++
		return &http.Response{StatusCode: 204, Body: io.NopCloser(strings.NewReader(""))}, nil
	})}
	handler := destinationProbeRoutes(project, token, client)
	for _, item := range []struct {
		project, bearer string
		status          int
	}{
		{project, "", 401},
		{"00000000-0000-0000-0000-000000000002", token, 401},
		{project, "whdr_" + strings.Repeat("b", 64), 401},
		{project, token, 200},
	} {
		request := httptest.NewRequest(http.MethodPost, "/api/v1/destination-probes/",
			strings.NewReader(`{"url":"https://example.com/receiver"}`))
		request.Header.Set("Authorization", "Bearer "+item.bearer)
		request.Header.Set("X-Hookstride-Project", item.project)
		result := httptest.NewRecorder()
		handler.ServeHTTP(result, request)
		if result.Code != item.status {
			t.Fatalf("unexpected HTTP %d, want %d", result.Code, item.status)
		}
	}
	if requests != 1 {
		t.Fatalf("expected one authorized check, got %d", requests)
	}
}

func TestDestinationProbeOnlyChecksHTTPS(t *testing.T) {
	client := &http.Client{Transport: probeTransport(func(r *http.Request) (*http.Response, error) {
		t.Fatal("invalid URL reached transport")
		return nil, nil
	})}
	for _, body := range []string{
		`{"url":"http://example.com"}`,
		`{"url":"https://example.com:8443/"}`,
		`{"url":"https://name:secret@example.com/"}`,
		`{"url":"https://example.com/#target"}`,
		`{"url":"https://example.com"}{}`,
	} {
		result := httptest.NewRecorder()
		probeDestination(result, httptest.NewRequest(http.MethodPost, "/", strings.NewReader(body)), client)
		if result.Code != http.StatusBadRequest {
			t.Fatalf("got %d for invalid URL", result.Code)
		}
	}
}

func TestDestinationProbeUsesHeadAndRecognizesPostOnlyReceiver(t *testing.T) {
	for _, status := range []int{204, 401, 403, 405, 404, 503, 307} {
		client := &http.Client{
			Transport: probeTransport(func(r *http.Request) (*http.Response, error) {
				if r.Method != http.MethodHead || r.URL.Path != "/receiver" || r.Header.Get("Authorization") != "" {
					t.Fatal("probe changed path or forwarded authentication")
				}
				return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(""))}, nil
			}),
		}
		result := httptest.NewRecorder()
		body := strings.NewReader(`{"url":"https://example.com/receiver"}`)
		probeDestination(result, httptest.NewRequest(http.MethodPost, "/", body), client)
		var response struct {
			Reachable bool
			Status    int
		}
		if result.Code != http.StatusOK || json.Unmarshal(result.Body.Bytes(), &response) != nil ||
			response.Status != status || response.Reachable != (status == 204 || status == 401 || status == 403 || status == 405) {
			t.Fatalf("unexpected response for %d: %s", status, result.Body)
		}
	}
}
