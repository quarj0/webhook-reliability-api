package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"sync/atomic"
	"testing"
	"time"
)

// Only isolated tests can use a direct loopback receiver; the runtime
// deliveryReceiverClient now always requires an explicit filtering proxy.
func fixtureDirectReceiverClient(parallelism int) *http.Client {
	transport := deliveryTransportDefaults(parallelism)
	transport.DialContext = (&net.Dialer{Timeout: 2 * time.Second}).DialContext
	return receiverHTTPClient(transport)
}

func TestDeliveryReceiverNeverFallsBackToDirectDial(t *testing.T) {
	var direct atomic.Int32
	receiver := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		direct.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer receiver.Close()
	missing := deliveryReceiverClient(nil, 2)
	if response, err := missing.Post(receiver.URL, "application/json", http.NoBody); !errors.Is(err, errProxyUnavailable) {
		if response != nil {
			response.Body.Close()
		}
		t.Fatalf("missing proxy did not fail closed: %v", err)
	}
	proxyHits := atomic.Int32{}
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		proxyHits.Add(1)
		if r.Method == http.MethodConnect {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		// A redirect to a private target must not be followed.
		w.Header().Set("Location", receiver.URL)
		w.WriteHeader(http.StatusFound)
	}))
	defer proxy.Close()
	config, err := url.Parse(proxy.URL)
	if err != nil {
		t.Fatal(err)
	}
	client := deliveryReceiverClient(config, 2)
	defer client.CloseIdleConnections()
	transport := client.Transport.(*http.Transport)
	original := config.Host
	config.Host = receiver.Listener.Addr().String()
	req, _ := http.NewRequest(http.MethodPost, "http://example.com/fixture", http.NoBody)
	first, err := transport.Proxy(req)
	if err != nil || first.Host != original {
		t.Fatal("caller mutation changed proxy")
	}
	first.Host = config.Host
	second, err := transport.Proxy(req)
	if err != nil || second.Host != original {
		t.Fatal("proxy result mutation changed pin")
	}
	if conn, err := transport.DialContext(context.Background(), "tcp", config.Host); !errors.Is(err, errProxyPolicy) {
		if conn != nil {
			conn.Close()
		}
		t.Fatalf("direct dial not rejected: %v", err)
	}
	t.Setenv("NO_PROXY", "*")
	response, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	if response.StatusCode != http.StatusFound || proxyHits.Load() != 1 || direct.Load() != 0 {
		t.Fatal("redirect or proxy pin violated")
	}
	private, err := client.Post("https://127.0.0.1/fixture", "application/json", http.NoBody)
	if private != nil {
		private.Body.Close()
	}
	if !errors.Is(err, errProxyPolicy) || direct.Load() != 0 || proxyHits.Load() != 2 {
		t.Fatal("private CONNECT was not denied by filtering proxy")
	}
	invalid := &url.URL{Scheme: "ftp", Host: original}
	if response, err := deliveryReceiverClient(invalid, 2).Do(req); !errors.Is(err, errProxyUnavailable) {
		if response != nil {
			response.Body.Close()
		}
		t.Fatal("invalid proxy did not fail closed")
	}
}
