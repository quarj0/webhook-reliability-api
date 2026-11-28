package main

import (
	"crypto/tls"
	"net/http"
	"net/http/httptrace"
	"log/slog"
	"os"
	"sync/atomic"
	"sync"
	"time"
)

// All durations are offsets from HTTP dispatch start, not additive phases.
// DNS/connect callbacks may overlap or repeat. A proxy can hide receiver DNS.
type deliveryHTTPObservation struct {
	ConnectionUS, RequestWrittenUS, FirstByteUS, HeadersUS *int64
	DNSUS, ConnectUS, TLSUS *int64
	Reused bool
	HasConnection bool
}

type deliveryHTTPTrace struct {
	mu sync.Mutex
	start time.Time
	dns, tls time.Time
	connect map[string]time.Time
	value deliveryHTTPObservation
}

func startDeliveryHTTPTrace(req *http.Request, start time.Time) (*http.Request,*deliveryHTTPTrace) {
	t := &deliveryHTTPTrace{start:start,connect:make(map[string]time.Time)}
	elapsed := func(from time.Time) *int64 {
		us := max(int64(0),time.Since(from).Microseconds())
		return &us
	}
	trace := &httptrace.ClientTrace{
		DNSStart:func(httptrace.DNSStartInfo){
			t.mu.Lock(); defer t.mu.Unlock()
			t.dns=time.Now()
		},
		DNSDone:func(info httptrace.DNSDoneInfo){
			t.mu.Lock(); defer t.mu.Unlock()
			if !t.dns.IsZero() && info.Err==nil {t.value.DNSUS=elapsed(t.dns)}
		},
		ConnectStart:func(network,addr string){
			t.mu.Lock(); defer t.mu.Unlock()
			if len(t.connect)<32 {t.connect[network+" "+addr]=time.Now()}
		},
		ConnectDone:func(network,addr string,err error){
			t.mu.Lock(); defer t.mu.Unlock()
			key:=network+" "+addr
			if began,ok:=t.connect[key];ok && err==nil {t.value.ConnectUS=elapsed(began)}
			delete(t.connect,key)
		},
		TLSHandshakeStart:func(){
			t.mu.Lock(); defer t.mu.Unlock()
			t.tls=time.Now()
		},
		TLSHandshakeDone:func(_ tls.ConnectionState,err error){
			t.mu.Lock(); defer t.mu.Unlock()
			if !t.tls.IsZero() && err==nil {t.value.TLSUS=elapsed(t.tls)}
		},
		GotConn:func(info httptrace.GotConnInfo){
			t.mu.Lock(); defer t.mu.Unlock()
			t.value.ConnectionUS=elapsed(t.start)
			t.value.Reused=info.Reused
			t.value.HasConnection=true
		},
		WroteRequest:func(info httptrace.WroteRequestInfo){
			t.mu.Lock(); defer t.mu.Unlock()
			if info.Err==nil {t.value.RequestWrittenUS=elapsed(t.start)}
		},
		GotFirstResponseByte:func(){
			t.mu.Lock(); defer t.mu.Unlock()
			t.value.FirstByteUS=elapsed(t.start)
		},
	}
	return req.WithContext(httptrace.WithClientTrace(req.Context(),trace)),t
}

func (t *deliveryHTTPTrace) snapshot(headers time.Time, success bool) deliveryHTTPObservation {
	t.mu.Lock()
	defer t.mu.Unlock()
	out:=t.value
	if success {
		us:=max(int64(0),headers.Sub(t.start).Microseconds())
		out.HeadersUS=&us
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
		attrs := []any{"has_connection",o.HasConnection,"connection_reused",o.Reused}
		for _, field := range []struct{ name string; value *int64 }{
			{"connection_ready_us",o.ConnectionUS},{"request_written_us",o.RequestWrittenUS},
			{"first_byte_us",o.FirstByteUS},{"headers_us",o.HeadersUS},
			{"dns_us",o.DNSUS},{"connect_us",o.ConnectUS},{"tls_us",o.TLSUS},
		} {
			if field.value != nil {
				attrs=append(attrs,field.name,*field.value)
			}
		}
		slog.Info("delivery HTTP timing sample",attrs...)
	}
}
