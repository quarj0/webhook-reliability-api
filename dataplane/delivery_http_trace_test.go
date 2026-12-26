package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"slices"
	"testing"
	"time"
)

func TestDeliveryHTTPTraceColdAndWarm(t *testing.T) {
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))
	defer server.Close()
	client := deliveryReceiverClient(nil, 4)
	defer client.CloseIdleConnections()
	// Trust only the disposable fixture CA in this test. Production TLS
	// verification and proxy policies are unchanged.
	transport := client.Transport.(*http.Transport)
	transport.TLSClientConfig = server.Client().Transport.(*http.Transport).TLSClientConfig.Clone()
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	cold, warm := []float64{}, []float64{}
	for i := 0; i < 40; i++ {
		wantReuse := i%2 == 1
		if !wantReuse {
			client.CloseIdleConnections()
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL, nil)
		if err != nil {
			t.Fatal(err)
		}
		start := time.Now()
		req, trace := startDeliveryHTTPTrace(req, start)
		resp, err := client.Do(req)
		headers := time.Now()
		if err != nil {
			t.Fatal(err)
		}
		if _, err = io.Copy(io.Discard, resp.Body); err != nil {
			resp.Body.Close()
			t.Fatal(err)
		}
		resp.Body.Close()
		o := trace.snapshot(headers, true)
		if !o.HasConnection || o.Reused != wantReuse || o.ConnectionUS == nil || o.FirstByteUS == nil || o.HeadersUS == nil || o.RequestWrittenUS == nil {
			t.Fatalf("request %d: expected reuse=%v, observed %+v", i, wantReuse, o)
		}
		if *o.ConnectionUS > *o.HeadersUS || *o.FirstByteUS > *o.HeadersUS {
			t.Fatal("trace offsets exceed header arrival")
		}
		if wantReuse {
			if o.TLSUS != nil {
				t.Fatal("reused connection unexpectedly negotiated TLS")
			}
			warm = append(warm, float64(*o.HeadersUS)/1000)
		} else {
			if o.TLSUS == nil || o.ConnectUS == nil {
				t.Fatal("cold TLS/TCP setup not measured")
			}
			cold = append(cold, float64(*o.HeadersUS)/1000)
		}
	}
	for _, sample := range []struct {
		name   string
		values []float64
	}{{"cold", cold}, {"warm", warm}} {
		slices.Sort(sample.values)
		t.Logf("%s TLS loopback headers: n=%d p50=%.2fms p95=%.2fms p99=%.2fms", sample.name, len(sample.values), loadPercentile(sample.values, .5), loadPercentile(sample.values, .95), loadPercentile(sample.values, .99))
	}
	if transport.MaxIdleConns <= 0 || transport.MaxIdleConns > 128 {
		t.Fatal("unbounded idle connection pool")
	}
}

func TestDeliveryHTTPTraceDisabledByDefault(t *testing.T) {
	t.Setenv("HOOKSTRIDE_GO_HTTP_TIMING", "")
	if configuredDeliveryHTTPObserver() != nil {
		t.Fatal("diagnostics must be opt-in")
	}
}

func TestDeliveryHTTPTraceHTTPSProxyOnlyTLS(t *testing.T) {
	proxy := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Host != "receiver.example.invalid" {
			t.Error("incorrect proxy request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		// This isolated proxy fixture terminates the HTTP test request here;
		// it never resolves or connects to an external receiver.
		w.WriteHeader(http.StatusNoContent)
	}))
	defer proxy.Close()
	addr, err := url.Parse(proxy.URL)
	if err != nil {
		t.Fatal(err)
	}
	client := deliveryReceiverClient(addr, 1)
	defer client.CloseIdleConnections()
	client.Transport.(*http.Transport).TLSClientConfig = proxy.Client().Transport.(*http.Transport).TLSClientConfig.Clone()
	req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, "http://receiver.example.invalid/test", nil)
	if err != nil {
		t.Fatal(err)
	}
	req, trace := startDeliveryHTTPTrace(req, time.Now())
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	o := trace.snapshot(time.Now(), true)
	if resp.StatusCode != http.StatusNoContent || !o.HasConnection || o.Reused ||
		o.NetworkPath != "egress_proxy" || o.TLSPeer != "proxy" || o.TLSUS == nil {
		t.Fatalf("expected actual proxy-side TLS only, got %+v", o)
	}
}
