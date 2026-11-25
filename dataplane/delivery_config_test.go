package main

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"sync/atomic"
	"testing"
)

func TestSyntheticClientUsesProxyEvenWhenNoProxyWouldMatch(t *testing.T) {
	var direct atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		direct.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer receiver.Close()
	t.Setenv("NO_PROXY", "*")
	proxied := make(chan string, 1)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		proxied <- r.Method + " " + r.Host
		w.WriteHeader(http.StatusForbidden)
	}))
	defer proxy.Close()
	proxyURL, err := url.Parse(proxy.URL)
	if err != nil {
		t.Fatal(err)
	}
	client := syntheticReceiverClient(proxyURL)
	defer client.CloseIdleConnections()
	if resp, err := client.Post(receiver.URL, "application/json", http.NoBody); err == nil {
		resp.Body.Close()
		t.Fatal("denied proxy request succeeded")
	}
	select {
	case request := <-proxied:
		if request != "CONNECT "+receiver.Listener.Addr().String() {
			t.Fatalf("unexpected proxy request %q", request)
		}
	default:
		t.Fatal("the proxy did not receive the request")
	}
	if direct.Load() != 0 {
		t.Fatal("the client bypassed the proxy")
	}
}
