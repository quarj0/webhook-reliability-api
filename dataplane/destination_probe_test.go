package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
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
	handler := destinationProbeRoutes(project, token, "", client)
	for _, item := range []struct {
		project, bearer string
		status          int
	}{
		{project, "", 401},
		{"00000000-0000-0000-0000-000000000002", token, 401},
		{project, "whdr_" + strings.Repeat("b", 64), 401},
		{project, token, 200},
	} {
		request := httptest.NewRequest(http.MethodPost, privateDestinationToolsV2Base+"reachability/",
			strings.NewReader(`{"url":"https://example.com/receiver"}`))
		request.Header.Set("Authorization", "Bearer "+item.bearer)
		request.Header.Set("X-Hookstride-Project", item.project)
		result := httptest.NewRecorder()
		handler.ServeHTTP(result, request)
		if result.Header().Get(privateDestinationToolsV2Marker) != "1" {
			t.Fatal("missing private probe marker")
		}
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
		`{"url":"https://127.0.0.1/"}`,
		`{"url":"https://169.254.169.254/"}`,
		`{"url":"https://100.64.0.1/"}`,
		`{"url":"https://192.0.2.5/"}`,
		`{"url":"https://198.18.0.1/"}`,
		`{"url":"https://198.51.100.1/"}`,
		`{"url":"https://203.0.113.1/"}`,
		`{"url":"https://[64:ff9b::a00:1]/"}`,
		`{"url":"https://[2001:db8::1]/"}`,
		`{"url":"https://[::ffff:10.0.0.1]/"}`,
		`{"url":"https://[fc00::1]/"}`,
		`{"url":"https://localhost./"}`,
		`{"url":"https://service.internal/"}`,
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

func TestDelegatedDestinationProbeCredentialAndTransportBoundary(t *testing.T) {
	pilot := "00000000-0000-0000-0000-000000000001"
	other := "00000000-0000-0000-0000-000000000002"
	pilotKey := "whdr_" + strings.Repeat("a", 64)
	service := "whprobe_" + strings.Repeat("b", 64)
	requests := 0
	client := syntheticReceiverClient(&url.URL{Scheme: "http", Host: "proxy.example.test:3128"})
	client.Transport = probeTransport(func(r *http.Request) (*http.Response, error) {
		requests++
		if r.Method != http.MethodHead || r.Header.Get("Authorization") != "" ||
			r.Header.Get("X-Hookstride-Project") != "" || r.URL.Hostname() != "example.com" {
			t.Fatal("probe exposed private headers or changed request target")
		}
		return &http.Response{
			StatusCode: http.StatusTemporaryRedirect,
			Header:     http.Header{"Location": {"https://example.net/redirect"}},
			Body:       io.NopCloser(strings.NewReader("")),
		}, nil
	})
	handler := destinationProbeRoutes(pilot, pilotKey, service, client)
	for _, item := range []struct {
		path, key, project string
		status             int
	}{
		{"/api/v1/destination-probes/delegated/", pilotKey, pilot, 401},
		{"/api/v1/destination-probes/delegated/", service, "", 401},
		{"/api/v1/destination-probes/", service, pilot, 401},
		{"/go/api/v1/destination-probes/delegated/", service, other, 404},
		{"/api/v1/destination-probes/delegated/", service, pilot, 200},
		{"/api/v1/destination-probes/delegated/", service, other, 200},
		{privateDestinationToolsV2Base + "reachability/delegated/", pilotKey, pilot, 401},
		{privateDestinationToolsV2Base + "reachability/delegated/", service, "", 401},
		{privateDestinationToolsV2Base + "reachability/", service, pilot, 401},
		{"/go" + privateDestinationToolsV2Base + "reachability/delegated/", service, other, 404},
		{privateDestinationToolsV2Base + "reachability/delegated/", service, pilot, 200},
		{privateDestinationToolsV2Base + "reachability/delegated/", service, other, 200},
	} {
		req := httptest.NewRequest(http.MethodPost, item.path, strings.NewReader(`{"url":"https://example.com/receiver"}`))
		req.Header.Set("Authorization", "Bearer "+item.key)
		req.Header.Set("X-Hookstride-Project", item.project)
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		if (res.Header().Get(privateDestinationToolsV2Marker) == "1") != strings.HasPrefix(item.path, privateDestinationToolsV2Base) {
			t.Fatal("wrong probe marker")
		}
		if res.Code != item.status || (res.Code == 200 && !strings.Contains(res.Body.String(), `"reachable":false`)) {
			t.Fatalf("unexpected response: %d %s", res.Code, res.Body.String())
		}
	}
	for _, header := range []string{"Authorization", "X-Hookstride-Project"} {
		req := httptest.NewRequest(http.MethodPost, privateDestinationToolsV2Base+"reachability/delegated/", strings.NewReader(`{"url":"https://example.com/receiver"}`))
		req.Header.Set("Authorization", "Bearer "+service)
		req.Header.Set("X-Hookstride-Project", other)
		req.Header.Add(header, req.Header.Get(header))
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		if res.Code != 401 {
			t.Fatal("ambiguous delegated scope accepted")
		}
	}
	if requests != 4 {
		t.Fatalf("expected four HEADs without redirects, got %d", requests)
	}
}

func TestDestinationProbeHonorsFilteringProxyDenial(t *testing.T) {
	requests := make(chan string, 1)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests <- r.Method + " " + r.Host
		w.WriteHeader(http.StatusForbidden)
	}))
	defer proxy.Close()
	proxyURL, err := url.Parse(proxy.URL)
	if err != nil {
		t.Fatal(err)
	}
	client, err := destinationProbeClient(proxyURL)
	if err != nil {
		t.Fatal(err)
	}
	defer client.CloseIdleConnections()
	result := httptest.NewRecorder()
	probeDestination(result, httptest.NewRequest(http.MethodPost, "/",
		strings.NewReader(`{"url":"https://example.com/receiver"}`)), client)
	if result.Code != http.StatusOK || !strings.Contains(result.Body.String(), `"reachable":false`) {
		t.Fatalf("proxy denial must fail closed: %d %s", result.Code, result.Body.String())
	}
	select {
	case request := <-requests:
		if request != "CONNECT example.com:443" {
			t.Fatalf("unexpected proxy request: %s", request)
		}
	default:
		t.Fatal("destination probe bypassed filtering proxy")
	}
}

func TestDelegatedProbeHealthRequiresConfiguredAuthorizationAndNeverDelivers(t *testing.T) {
	outbound := &http.Client{Transport: probeTransport(func(r *http.Request) (*http.Response, error) {
		t.Fatal("health check attempted outbound delivery")
		return nil, nil
	})}
	for _, token := range []string{"", "invalid", "whprobe_" + strings.Repeat("a", 64)} {
		server := httptest.NewServer(destinationProbeRoutes("", "", token, outbound))
		err := checkDelegatedProbeRoute(server.Client(), server.URL)
		server.Close()
		if (err == nil) != validDestinationProbeServiceToken(token) {
			t.Fatalf("incorrect readiness for configured service token: %v", err)
		}
	}
}

func TestDestinationProbeTransportCannotDialDestinationDirectly(t *testing.T) {
	if _, err := destinationProbeClient(nil); !errors.Is(err, errProxyUnavailable) {
		t.Fatalf("missing proxy must fail closed: %v", err)
	}
	proxy, err := url.Parse("http://proxy.example.test:3128")
	if err != nil {
		t.Fatal(err)
	}
	client, err := destinationProbeClient(proxy)
	if err != nil {
		t.Fatal(err)
	}
	defer client.CloseIdleConnections()
	transport := client.Transport.(*http.Transport)
	for _, target := range []string{"example.com:443", "127.0.0.1:443", "169.254.169.254:443", "proxy.example.test:443"} {
		conn, err := transport.DialContext(context.Background(), "tcp", target)
		if conn != nil {
			conn.Close()
		}
		if !errors.Is(err, errProxyPolicy) {
			t.Fatalf("direct dial to %s was not rejected by policy: %v", target, err)
		}
	}
}


func TestDestinationProbeClientPinsValidatedProxyConfiguration(t *testing.T) {
	proxy, err := url.Parse("http://proxy.example.test:3128")
	if err != nil {
		t.Fatal(err)
	}
	client, err := destinationProbeClient(proxy)
	if err != nil {
		t.Fatal(err)
	}
	defer client.CloseIdleConnections()
	// A caller-owned configuration object is not the transport's mutable state.
	proxy.Host = "127.0.0.1:443"
	transport := client.Transport.(*http.Transport)
	request := httptest.NewRequest(http.MethodHead, "https://example.com/receiver", nil)
	selected, err := transport.Proxy(request)
	if err != nil || selected.String() != "http://proxy.example.test:3128" {
		t.Fatalf("configured proxy identity changed: %v %v", selected, err)
	}
	for _, raw := range []string{
		"http://name:secret@proxy.example.test:3128",
		"http://proxy.example.test:3128/path",
		"http://proxy.example.test:3128?unexpected",
	} {
		invalid, err := url.Parse(raw)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := destinationProbeClient(invalid); !errors.Is(err, errProxyUnavailable) {
			t.Fatalf("unsafe proxy configuration admitted: %v", err)
		}
	}
}
