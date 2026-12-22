package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/pem"
	"errors"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

type mtlsTestAuthority struct {
	certificate *x509.Certificate
	key         *ecdsa.PrivateKey
}

func newMTLSTestAuthority(t *testing.T, now time.Time) mtlsTestAuthority {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{
		SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "test-ca"},
		NotBefore: now.Add(-time.Hour), NotAfter: now.Add(time.Hour),
		BasicConstraintsValid: true, IsCA: true,
		KeyUsage: x509.KeyUsageCertSign | x509.KeyUsageDigitalSignature,
	}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	certificate, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	return mtlsTestAuthority{certificate, key}
}

func (a mtlsTestAuthority) issue(t *testing.T, serial int64, template *x509.Certificate) ([]byte, []byte) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template.SerialNumber = big.NewInt(serial)
	der, err := x509.CreateCertificate(rand.Reader, template, a.certificate, &key.PublicKey, a.key)
	if err != nil {
		t.Fatal(err)
	}
	private, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}),
		pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: private})
}

func mtlsClientTemplate(now time.Time) *x509.Certificate {
	return &x509.Certificate{
		Subject:   pkix.Name{CommonName: "destination-client"},
		NotBefore: now.Add(-time.Minute), NotAfter: now.Add(time.Minute * 30),
		KeyUsage:    x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth},
	}
}

func TestDeliveryMTLSCredentialValidation(t *testing.T) {
	now := time.Now()
	authority := newMTLSTestAuthority(t, now)
	cert, key := authority.issue(t, 2, mtlsClientTemplate(now))
	_, otherKey := authority.issue(t, 3, mtlsClientTemplate(now))
	serverOnly := mtlsClientTemplate(now)
	serverOnly.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}
	serverCert, serverKey := authority.issue(t, 4, serverOnly)
	expired := mtlsClientTemplate(now)
	expired.NotBefore, expired.NotAfter = now.Add(-time.Hour), now.Add(-time.Minute)
	expiredCert, expiredKey := authority.issue(t, 5, expired)
	future := mtlsClientTemplate(now)
	future.NotBefore = now.Add(time.Minute)
	futureCert, futureKey := authority.issue(t, 6, future)
	caPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: authority.certificate.Raw})
	if _, err := parseDeliveryClientCertificate(append(bytes.Clone(cert), caPEM...), key, now); err != nil {
		t.Fatalf("valid chain: %v", err)
	}
	for _, tc := range []struct {
		name      string
		cert, key []byte
	}{
		{"mismatched", cert, otherKey},
		{"server-only", serverCert, serverKey},
		{"expired", expiredCert, expiredKey},
		{"future", futureCert, futureKey},
		{"certificate garbage", append(bytes.Clone(cert), []byte("garbage")...), key},
		{"invalid leading cert block", append([]byte("-----BEGIN CERTIFICATE-----\ninvalid!\n-----END CERTIFICATE-----\n"), cert...), key},
		{"invalid leading key block", cert, append([]byte("-----BEGIN PRIVATE KEY-----\ninvalid!\n-----END PRIVATE KEY-----\n"), key...)},
		{"multiple keys", cert, append(bytes.Clone(key), otherKey...)},
		{"oversize certificate", make([]byte, maxMTLSCertificateBytes+1), key},
		{"oversize key", cert, make([]byte, maxMTLSPrivateKeyBytes+1)},
		{"empty", nil, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := parseDeliveryClientCertificate(tc.cert, tc.key, now); !errors.Is(err, errMTLSCredential) {
				t.Fatalf("expected sanitized validation error, got %v", err)
			}
		})
	}
}

// A test-only CONNECT proxy maps one fixed public-looking hostname to an
// ephemeral loopback TLS receiver. Production URL and proxy validation remain
// unchanged; never run this fixture proxy outside a test.
func mtlsFixtureProxy(t *testing.T, receiverAddress string, connects *atomic.Int64) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		connects.Add(1)
		if r.Method != http.MethodConnect || r.Host != "receiver.example:443" {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		upstream, err := net.DialTimeout("tcp", receiverAddress, time.Second)
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		defer upstream.Close()
		conn, rw, err := w.(http.Hijacker).Hijack()
		if err != nil {
			return
		}
		defer conn.Close()
		_, _ = rw.WriteString("HTTP/1.1 200 Connection Established\r\n\r\n")
		_ = rw.Flush()
		done := make(chan struct{})
		go func() {
			_, _ = io.Copy(upstream, rw)
			_ = upstream.Close()
			close(done)
		}()
		_, _ = io.Copy(conn, upstream)
		_ = conn.Close()
		<-done
	}))
}

func TestDeliveryMTLSScopedSignedRequestThroughProxy(t *testing.T) {
	now := time.Now()
	authority := newMTLSTestAuthority(t, now)
	cert, key := authority.issue(t, 2, mtlsClientTemplate(now))
	serverTemplate := mtlsClientTemplate(now)
	serverTemplate.DNSNames = []string{"receiver.example"}
	serverTemplate.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}
	serverCert, serverKey := authority.issue(t, 3, serverTemplate)
	serverPair, err := tls.X509KeyPair(serverCert, serverKey)
	if err != nil {
		t.Fatal(err)
	}
	trust := x509.NewCertPool()
	trust.AddCert(authority.certificate)
	secret := []byte("fixture-signing-secret")
	var requests atomic.Int64
	receiver := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		body, err := io.ReadAll(r.Body)
		if err != nil || len(r.TLS.VerifiedChains) == 0 ||
			r.TLS.PeerCertificates[0].SerialNumber.Int64() != 2 {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
		mac.Write(body)
		if !hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.Header().Set("Location", "https://unrelated.example/receive")
		w.WriteHeader(http.StatusTemporaryRedirect)
	}))
	receiver.TLS = &tls.Config{
		MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{serverPair},
		ClientAuth: tls.RequireAndVerifyClientCert, ClientCAs: trust,
	}
	receiver.StartTLS()
	defer receiver.Close()
	var connects atomic.Int64
	proxyServer := mtlsFixtureProxy(t, receiver.Listener.Addr().String(), &connects)
	defer proxyServer.Close()
	proxy, err := url.Parse(proxyServer.URL)
	if err != nil {
		t.Fatal(err)
	}
	scope := destinationScope{
		project:     "11111111-1111-4111-8111-111111111111",
		destination: "22222222-2222-4222-8222-222222222222",
	}
	target := deliveryTarget{scope: scope, url: "https://receiver.example/receive", secret: secret}
	makeRequest := func(t *testing.T) *http.Request {
		t.Helper()
		req, err := signedDeliveryRequest(t.Context(), target, deliveryJob{
			id:        "33333333-3333-4333-8333-333333333333",
			eventType: "test", createdAt: now, payload: []byte("{}"),
		}, now)
		if err != nil {
			t.Fatal(err)
		}
		return req
	}
	makeClient := func(t *testing.T, cert, key []byte, root *x509.CertPool) *destinationMTLSClient {
		t.Helper()
		c, err := newDestinationMTLSClient(scope, target.url, proxy, cert, key, now)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(c.closeIdleConnections)
		// Test-only server trust; production uses system roots.
		c.client.Transport.(*http.Transport).TLSClientConfig.RootCAs = root
		return c
	}
	client := makeClient(t, cert, key, trust)
	foreign := scope
	foreign.project = "44444444-4444-4444-8444-444444444444"
	if _, err := client.do(foreign, makeRequest(t)); !errors.Is(err, errMTLSScope) {
		t.Fatalf("foreign scope: %v", err)
	}
	foreign = scope
	foreign.destination = "55555555-5555-4555-8555-555555555555"
	if _, err := client.do(foreign, makeRequest(t)); !errors.Is(err, errMTLSScope) {
		t.Fatalf("same-host foreign destination: %v", err)
	}
	changedURL := makeRequest(t)
	changedURL.URL.Path = "/different"
	if _, err := client.do(scope, changedURL); !errors.Is(err, errMTLSScope) {
		t.Fatalf("changed URL: %v", err)
	}
	if connects.Load() != 0 {
		t.Fatal("wrong scope or URL reached the proxy")
	}
	tracedRequest, trace := startDeliveryHTTPTrace(makeRequest(t), time.Now())
	response, err := client.do(scope, tracedRequest)
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	observation := trace.snapshot(time.Now(), true)
	if !observation.HasConnection || observation.Reused || observation.NetworkPath != "egress_proxy" ||
		observation.ConnectUS == nil || observation.TLSUS == nil || *observation.TLSUS <= 0 ||
		observation.TLSPeer != "receiver" || !trace.manualTLS {
		t.Fatalf("missing actual mTLS receiver handshake evidence: %+v", observation)
	}
	if response.StatusCode != http.StatusTemporaryRedirect || requests.Load() != 1 || connects.Load() != 1 {
		t.Fatalf("expected one signed, mutually authenticated request and no redirect: %d requests=%d connects=%d", response.StatusCode, requests.Load(), connects.Load())
	}
	if _, err := client.do(scope, makeRequest(t)); !errors.Is(err, errMTLSScope) {
		t.Fatalf("reused transport: %v", err)
	}
	untrustedServer := makeClient(t, cert, key, x509.NewCertPool())
	if response, err := untrustedServer.do(scope, makeRequest(t)); !errors.Is(err, errMTLSRequest) {
		if response != nil {
			response.Body.Close()
		}
		t.Fatalf("expected sanitized failure for untrusted server certificate: %v", err)
	}
	otherAuthority := newMTLSTestAuthority(t, now)
	wrongCert, wrongKey := otherAuthority.issue(t, 4, mtlsClientTemplate(now))
	untrustedClient := makeClient(t, wrongCert, wrongKey, trust)
	if response, err := untrustedClient.do(scope, makeRequest(t)); !errors.Is(err, errMTLSRequest) {
		if response != nil {
			response.Body.Close()
		}
		t.Fatalf("expected sanitized failure for untrusted client certificate: %v", err)
	}
	if requests.Load() != 1 {
		t.Fatal("TLS failures reached receiver handler")
	}
	for _, raw := range []string{"", "https://proxy.example:443"} {
		var candidate *url.URL
		if raw != "" {
			candidate, _ = url.Parse(raw)
		}
		if _, err := newDestinationMTLSClient(scope, target.url, candidate, cert, key, now); !errors.Is(err, errMTLSProxy) {
			t.Fatalf("accepted direct or HTTPS proxy %q: %v", raw, err)
		}
	}
	if _, err := newDestinationMTLSClient(scope, strings.Replace(target.url, "https:", "http:", 1), proxy, cert, key, now); !errors.Is(err, errMTLSScope) {
		t.Fatalf("accepted plain HTTP receiver: %v", err)
	}
}

func TestDeliveryMTLSNeverSendsBodyToReceiverNotRequestingCertificate(t *testing.T) {
	now := time.Now()
	authority := newMTLSTestAuthority(t, now)
	cert, key := authority.issue(t, 2, mtlsClientTemplate(now))
	serverTemplate := &x509.Certificate{Subject: pkix.Name{CommonName: "receiver.example"}, DNSNames: []string{"receiver.example"}, NotBefore: now.Add(-time.Minute), NotAfter: now.Add(time.Hour), ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
	serverCert, serverKey := authority.issue(t, 3, serverTemplate)
	serverPair, err := tls.X509KeyPair(serverCert, serverKey)
	if err != nil {
		t.Fatal(err)
	}
	trust := x509.NewCertPool()
	trust.AddCert(authority.certificate)
	var requests, connects atomic.Int64
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { requests.Add(1); w.WriteHeader(200) }))
	server.TLS = &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{serverPair}, ClientAuth: tls.NoClientCert}
	server.StartTLS()
	defer server.Close()
	proxyServer := mtlsFixtureProxy(t, server.Listener.Addr().String(), &connects)
	defer proxyServer.Close()
	proxy, _ := url.Parse(proxyServer.URL)
	scope := destinationScope{project: "11111111-1111-4111-8111-111111111111", destination: "22222222-2222-4222-8222-222222222222"}
	target := deliveryTarget{scope: scope, url: "https://receiver.example/receive", secret: []byte("test-only")}
	client, err := newDestinationMTLSClient(scope, target.url, proxy, cert, key, now)
	if err != nil {
		t.Fatal(err)
	}
	defer client.closeIdleConnections()
	client.client.Transport.(*http.Transport).TLSClientConfig.RootCAs = trust
	req, err := signedDeliveryRequest(t.Context(), target, deliveryJob{id: "33333333-3333-4333-8333-333333333333", eventType: "test", createdAt: now, payload: []byte("{}")}, now)
	if err != nil {
		t.Fatal(err)
	}
	if response, err := client.do(scope, req); !errors.Is(err, errMTLSRequest) {
		if response != nil {
			response.Body.Close()
		}
		t.Fatalf("receiver without client certificate request accepted: %v", err)
	}
	if requests.Load() != 0 || connects.Load() != 1 {
		t.Fatalf("body leaked or wrong proxy attempts: requests=%d connects=%d", requests.Load(), connects.Load())
	}
}
