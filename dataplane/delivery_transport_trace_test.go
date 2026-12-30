package main

import (
	"context"
	"crypto/tls"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httptrace"
	"slices"
	"sync"
	"testing"
	"time"
)

// Measure the actual delivery client's transport using a trusted, loopback
// TLS fixture. The production proxy and trust configuration are unchanged.
// HTTP trace callbacks can run on different goroutines.
func TestDeliveryTransportColdWarm(t *testing.T) {
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	client:=fixtureDirectReceiverClient(4)
	defer client.CloseIdleConnections()
	transport:=client.Transport.(*http.Transport)
	transport.TLSClientConfig=receiver.Client().Transport.(*http.Transport).TLSClientConfig.Clone()

	type traceSample struct {
		mu sync.Mutex
		connects, handshakes int
		reused bool
		connectedAt,tlsAt time.Time
		tcp,tls time.Duration
	}
	var coldMS,warmMS,tlsMS []float64
	for n:=0;n<40;n++ {
		cold:=n%8==0
		if cold {client.CloseIdleConnections()}
		s:=&traceSample{}
		trace:=&httptrace.ClientTrace{
			ConnectStart:func(_, _ string){s.mu.Lock();s.connectedAt=time.Now();s.mu.Unlock()},
			ConnectDone:func(_, _ string, err error){s.mu.Lock();defer s.mu.Unlock();if err==nil {s.connects++;s.tcp=time.Since(s.connectedAt)}},
			TLSHandshakeStart:func(){s.mu.Lock();s.tlsAt=time.Now();s.mu.Unlock()},
			TLSHandshakeDone:func(_ tls.ConnectionState,err error){s.mu.Lock();defer s.mu.Unlock();if err==nil {s.handshakes++;s.tls=time.Since(s.tlsAt)}},
			GotConn:func(info httptrace.GotConnInfo){s.mu.Lock();s.reused=info.Reused;s.mu.Unlock()},
		}
		ctx,cancel:=context.WithTimeout(t.Context(),3*time.Second)
		req,err:=http.NewRequestWithContext(httptrace.WithClientTrace(ctx,trace),http.MethodPost,receiver.URL,nil)
		if err!=nil {cancel();t.Fatal(err)}
		begin:=time.Now()
		resp,err:=client.Do(req)
		elapsed:=float64(time.Since(begin).Microseconds())/1000
		if err!=nil {cancel();t.Fatal(err)}
		_,err=io.Copy(io.Discard,resp.Body)
		resp.Body.Close()
		cancel()
		if err!=nil || resp.StatusCode!=204 {t.Fatalf("fixture response: %v %d",err,resp.StatusCode)}
		s.mu.Lock()
		reused,connects,handshakes,tlsTime:=s.reused,s.connects,s.handshakes,s.tls
		s.mu.Unlock()
		if cold {
			if reused || connects!=1 || handshakes!=1 {t.Fatalf("cold request %d: reused=%v tcp=%d tls=%d",n,reused,connects,handshakes)}
			coldMS=append(coldMS,elapsed)
			tlsMS=append(tlsMS,float64(tlsTime.Microseconds())/1000)
		} else {
			if !reused || connects!=0 || handshakes!=0 {t.Fatalf("warm request %d unexpectedly established a connection",n)}
			warmMS=append(warmMS,elapsed)
		}
	}
	for _,s:=range []struct{name string;values []float64}{{"cold headers",coldMS},{"warm headers",warmMS},{"cold TLS",tlsMS}} {
		slices.Sort(s.values)
		t.Logf("%s n=%d p50=%.2fms p95=%.2fms p99=%.2fms",s.name,len(s.values),loadPercentile(s.values,.5),loadPercentile(s.values,.95),loadPercentile(s.values,.99))
	}
}
