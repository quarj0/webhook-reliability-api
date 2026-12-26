package main

import (
	"context"
	"crypto/tls"
	"log/slog"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"os"
	"sync"
	"sync/atomic"
	"time"
)

// Connection/write/response offsets are measured from dispatch start.
// DNS/connect/TLS durations are successful client observations, not additive
// phases; callbacks may overlap or repeat. Proxies hide receiver DNS/TCP.
type deliveryHTTPObservation struct {
	ConnectionUS, RequestWrittenUS, FirstByteUS, HeadersUS *int64
	DNSUS, ConnectUS, TLSUS                                *int64
	Reused                                                 bool
	HasConnection                                          bool
	NetworkPath, TLSPeer                                   string
}

type deliveryHTTPTrace struct {
	mu          sync.Mutex
	start       time.Time
	dns, tls    time.Time
	connect     map[string]time.Time
	value       deliveryHTTPObservation
	proxyScheme string
	proxyTunnel bool
	manualTLS   bool
	tlsPeer     string
}

type deliveryHTTPTraceKey struct{}

func requestDeliveryTrace(ctx context.Context) *deliveryHTTPTrace {
	t, _ := ctx.Value(deliveryHTTPTraceKey{}).(*deliveryHTTPTrace)
	return t
}

// Record the configured path only when the transport actually selects it.
// A proxy's DNS/TCP callbacks concern the client-to-proxy hop.
func (t *deliveryHTTPTrace) selectPath(proxy *url.URL) {
	if t == nil {
		return
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	if proxy == nil {
		t.value.NetworkPath = "direct"
	} else {
		t.value.NetworkPath = "egress_proxy"
		t.proxyScheme = proxy.Scheme
	}
}

func (t *deliveryHTTPTrace) establishTunnel() {
	if t == nil {
		return
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	t.proxyTunnel = true
}

// Custom mTLS already completes the actual handshake before returning a
// connection. net/http's subsequent HandshakeContext is a no-op; never let
// its callbacks overwrite the measured exchange.
func (t *deliveryHTTPTrace) observeManualTLS(start time.Time, success bool) {
	if t == nil {
		return
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	t.manualTLS = true
	if success {
		us := max(int64(0), time.Since(start).Microseconds())
		t.value.TLSUS = &us
		t.value.TLSPeer = "receiver"
	}
}

func startDeliveryHTTPTrace(req *http.Request, start time.Time) (*http.Request, *deliveryHTTPTrace) {
	t := &deliveryHTTPTrace{start: start, connect: make(map[string]time.Time)}
	elapsed := func(from time.Time) *int64 {
		us := max(int64(0), time.Since(from).Microseconds())
		return &us
	}
	trace := &httptrace.ClientTrace{
		DNSStart: func(httptrace.DNSStartInfo) {
			t.mu.Lock()
			defer t.mu.Unlock()
			t.dns = time.Now()
		},
		DNSDone: func(info httptrace.DNSDoneInfo) {
			t.mu.Lock()
			defer t.mu.Unlock()
			if !t.dns.IsZero() && info.Err == nil {
				t.value.DNSUS = elapsed(t.dns)
			}
		},
		ConnectStart: func(network, addr string) {
			t.mu.Lock()
			defer t.mu.Unlock()
			if len(t.connect) < 32 {
				t.connect[network+" "+addr] = time.Now()
			}
		},
		ConnectDone: func(network, addr string, err error) {
			t.mu.Lock()
			defer t.mu.Unlock()
			key := network + " " + addr
			if began, ok := t.connect[key]; ok && err == nil {
				t.value.ConnectUS = elapsed(began)
			}
			delete(t.connect, key)
		},
		TLSHandshakeStart: func() {
			t.mu.Lock()
			defer t.mu.Unlock()
			if t.manualTLS {
				return
			}
			t.tls = time.Now()
			switch {
			case t.value.NetworkPath == "direct" || t.proxyTunnel || t.proxyScheme == "http":
				t.tlsPeer = "receiver"
			case t.proxyScheme == "https":
				t.tlsPeer = "proxy"
			default:
				t.tlsPeer = ""
			}
		},
		TLSHandshakeDone: func(_ tls.ConnectionState, err error) {
			t.mu.Lock()
			defer t.mu.Unlock()
			if !t.manualTLS && !t.tls.IsZero() && err == nil {
				t.value.TLSUS = elapsed(t.tls)
				t.value.TLSPeer = t.tlsPeer
			}
		},
		GotConn: func(info httptrace.GotConnInfo) {
			t.mu.Lock()
			defer t.mu.Unlock()
			t.value.ConnectionUS = elapsed(t.start)
			t.value.Reused = info.Reused
			t.value.HasConnection = true
		},
		WroteRequest: func(info httptrace.WroteRequestInfo) {
			t.mu.Lock()
			defer t.mu.Unlock()
			if info.Err == nil {
				t.value.RequestWrittenUS = elapsed(t.start)
			}
		},
		GotFirstResponseByte: func() {
			t.mu.Lock()
			defer t.mu.Unlock()
			t.value.FirstByteUS = elapsed(t.start)
		},
	}
	return req.WithContext(httptrace.WithClientTrace(context.WithValue(req.Context(), deliveryHTTPTraceKey{}, t), trace)), t
}

func (t *deliveryHTTPTrace) snapshot(headers time.Time, success bool) deliveryHTTPObservation {
	t.mu.Lock()
	defer t.mu.Unlock()
	out := t.value
	// A concurrent speculative dial may finish after GotConn selected an
	// already-pooled connection. Its phases do not belong to this request.
	if out.HasConnection && out.Reused {
		out.DNSUS, out.ConnectUS, out.TLSUS = nil, nil, nil
		out.TLSPeer = ""
	}
	if success {
		us := max(int64(0), headers.Sub(t.start).Microseconds())
		out.HeadersUS = &us
	}
	return out
}

func configuredDeliveryHTTPObserver() func(deliveryHTTPObservation) {
	if os.Getenv("HOOKSTRIDE_GO_HTTP_TIMING") != "1" {
		return nil
	}
	var seen atomic.Uint64
	return func(o deliveryHTTPObservation) {
		if seen.Add(1)%100 != 1 {
			return
		}
		attrs := []any{"has_connection", o.HasConnection, "connection_reused", o.Reused}
		for _, field := range []struct {
			name  string
			value *int64
		}{
			{"connection_ready_us", o.ConnectionUS}, {"request_written_us", o.RequestWrittenUS},
			{"first_byte_us", o.FirstByteUS}, {"headers_us", o.HeadersUS},
			{"dns_us", o.DNSUS}, {"connect_us", o.ConnectUS}, {"tls_us", o.TLSUS},
		} {
			if field.value != nil {
				attrs = append(attrs, field.name, *field.value)
			}
		}
		slog.Info("delivery HTTP timing sample", attrs...)
	}
}
