package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const inboundFixtureHost = "mtls-dev.example.com"
const inboundFixtureProject = "10000000-0000-4000-8000-000000000001"
const inboundFixtureKey = "whmtls_0000000000000000000000000000000000000000000000000000000000000001"

var fixtureInternal = sha256.Sum256([]byte("internal test fixture, never a bearer token"))

func inboundTestCA(t *testing.T) (*x509.Certificate, *ecdsa.PrivateKey) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "fixture CA"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	raw, err := x509.CreateCertificate(rand.Reader, tpl, tpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	ca, err := x509.ParseCertificate(raw)
	if err != nil {
		t.Fatal(err)
	}
	return ca, key
}
func inboundTestLeaf(t *testing.T, ca *x509.Certificate, signer *ecdsa.PrivateKey, server bool, serial int64) tls.Certificate {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tpl := &x509.Certificate{SerialNumber: big.NewInt(serial), NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(time.Hour), KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}}
	if server {
		tpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}
		tpl.DNSNames = []string{inboundFixtureHost}
	}
	raw, err := x509.CreateCertificate(rand.Reader, tpl, ca, &key.PublicKey, signer)
	if err != nil {
		t.Fatal(err)
	}
	return tls.Certificate{Certificate: [][]byte{raw}, PrivateKey: key}
}

type inboundMTLSFixtureStore struct {
	ingressStore
	calls      atomic.Int32
	rawPayload string
}

func (s *inboundMTLSFixtureStore) accept(_ context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	if key != fixtureInternal || len(input.Deliveries) != 1 {
		return nil, false, errAuthorization
	}
	if size := input.rawPayloadSizes[input.Deliveries[0].Endpoint]; size != measureRawPayload([]byte(s.rawPayload), rawOutboundJSON) {
		return nil, false, errAuthorization
	}
	s.calls.Add(1)
	return []event{{ID: inboundFixtureProject, Endpoint: input.Deliveries[0].Endpoint, Type: input.Deliveries[0].Type, Status: "pending"}}, false, nil
}
func TestInboundMTLSListenerRejectsUnverifiedConfiguredIdentity(t *testing.T) {
	ca, signer := inboundTestCA(t)
	serverPair := inboundTestLeaf(t, ca, signer, true, 2)
	clientPair := inboundTestLeaf(t, ca, signer, false, 3)
	bundle := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: ca.Raw})
	roots, err := inboundMTLSClientRoots(bundle, time.Now())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = inboundMTLSTLSConfig(inboundFixtureHost, serverPair, roots); err != nil {
		t.Fatal(err)
	}
	if _, err = inboundMTLSTLSConfig("mtls-dev.other.example.com", serverPair, roots); err == nil {
		t.Fatal("accepted wrong server certificate hostname")
	}
	if _, err = inboundMTLSTLSConfig(inboundFixtureHost, clientPair, roots); err == nil {
		t.Fatal("accepted client-only certificate as server identity")
	}
	leaf := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: clientPair.Certificate[0]})
	for _, raw := range [][]byte{
		nil,
		leaf,
		append(append([]byte{}, bundle...), leaf...),
		append(append([]byte{}, bundle...), []byte("malformed PEM")...),
		append([]byte("-----BEGIN CERTIFICATE-----\nmalformed\n"), bundle...),
		pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: []byte("synthetic")}),
	} {
		if _, err := inboundMTLSClientRoots(raw, time.Now()); err == nil {
			t.Fatal("accepted a non-CA or malformed trust bundle")
		}
	}
	if _, err = inboundMTLSClientRoots(bundle, time.Now().Add(2*time.Hour)); err == nil {
		t.Fatal("accepted expired CA")
	}
}

func TestInboundMTLSRealTLSAndScopedWrite(t *testing.T) {
	ca, signer := inboundTestCA(t)
	other, otherSigner := inboundTestCA(t)
	serverPair := inboundTestLeaf(t, ca, signer, true, 2)
	clientPair := inboundTestLeaf(t, ca, signer, false, 3)
	otherPair := inboundTestLeaf(t, other, otherSigner, false, 4)
	unboundPair := inboundTestLeaf(t, ca, signer, false, 5)
	roots := x509.NewCertPool()
	roots.AddCert(ca)
	cfg, err := inboundMTLSTLSConfig(inboundFixtureHost, serverPair, roots)
	if err != nil {
		t.Fatal(err)
	}
	fingerprint := sha256.Sum256(clientPair.Certificate[0])
	key := sha256.Sum256([]byte(inboundFixtureKey))
	store := &inboundMTLSFixtureStore{rawPayload: `{ }`}
	var scopeActive atomic.Bool
	scopeActive.Store(true)
	handler := inboundMTLSGate(inboundFixtureHost, func(_ context.Context, cert, external [32]byte) (boundMTLSIdentity, error) {
		if !scopeActive.Load() || cert != fingerprint || external != key {
			return boundMTLSIdentity{}, errAuthorization
		}
		return boundMTLSIdentity{external: external, certificate: cert, internal: fixtureInternal, project: inboundFixtureProject, environment: "production"}, nil
	}, mtlsEdgeWitness(strings.Repeat("e", 64), (api{publicV2API: true, writes: store}).routes()))
	srv := httptest.NewUnstartedServer(handler)
	srv.TLS = cfg
	srv.StartTLS()
	defer srv.Close()
	newClient := func(certs ...tls.Certificate) *http.Client {
		tr := &http.Transport{TLSClientConfig: &tls.Config{RootCAs: roots, ServerName: inboundFixtureHost, Certificates: certs, MinVersion: tls.VersionTLS12}}
		t.Cleanup(tr.CloseIdleConnections)
		return &http.Client{Transport: tr, Timeout: 3 * time.Second}
	}
	send := func(c *http.Client, path, token string) (int, error) {
		req, err := http.NewRequest(http.MethodPost, srv.URL+path, strings.NewReader(`{"endpoint":"10000000-0000-4000-8000-000000000002","event_type":"fixture","payload":{ }}`))
		if err != nil {
			t.Fatal(err)
		}
		req.Host = inboundFixtureHost
		req.Header.Set("Authorization", "Bearer "+token)
		resp, err := c.Do(req)
		if err != nil {
			return 0, err
		}
		defer resp.Body.Close()
		witness := resp.Header.Get("X-Hookstride-MTLS-Edge-Instance")
		if (resp.StatusCode == 201 && witness != strings.Repeat("e", 64)) ||
			(resp.StatusCode == 401 && witness != "") {
			t.Fatal("edge witness escaped its actual TLS binding")
		}
		return resp.StatusCode, nil
	}
	valid := newClient(clientPair)
	assert := func(c *http.Client, path, token string, want int) {
		t.Helper()
		got, err := send(c, path, token)
		if want == 0 {
			if err == nil {
				t.Fatal("expected TLS rejection")
			}
			return
		}
		if err != nil || got != want {
			t.Fatalf("%s: got %d %v want %d", path, got, err, want)
		}
	}
	const path = "/api/v2/events/"
	assert(valid, path, inboundFixtureKey, 201)
	malformed, err := http.NewRequest(http.MethodPost, srv.URL+path, strings.NewReader("{"))
	if err != nil {
		t.Fatal(err)
	}
	malformed.Host = inboundFixtureHost
	malformed.Header.Set("Authorization", "Bearer "+inboundFixtureKey)
	malformed.Header.Set("Content-Type", "application/json")
	proof, err := valid.Do(malformed)
	if err != nil {
		t.Fatal(err)
	}
	proof.Body.Close()
	if proof.StatusCode != 400 || proof.Header.Get("X-Hookstride-MTLS-Edge-Instance") != strings.Repeat("e", 64) {
		t.Fatal("authenticated malformed edge probe missing witness")
	}
	assert(newClient(), path, inboundFixtureKey, 0)
	assert(newClient(otherPair), path, inboundFixtureKey, 0)
	assert(newClient(unboundPair), path, inboundFixtureKey, 401)
	assert(valid, path, "whrk_wrong", 401)
	assert(valid, "/ingest/v2/source/", inboundFixtureKey, 404)
	assert(valid, "/api/v1/events/", inboundFixtureKey, 404)
	assert(valid, path+"?x=y", inboundFixtureKey, 404)
	scopeActive.Store(false)
	assert(valid, path, inboundFixtureKey, 401)
	scopeActive.Store(true)
	assert(valid, path, "whrk_local_mtls_fixture", 401)
	ordinary := httptest.NewRequest(http.MethodPost, "http://example.com/api/v2/events/", nil)
	ordinary.Header.Set("Authorization", "Bearer "+inboundFixtureKey)
	if _, ok := keyDigest(ordinary); ok {
		t.Fatal("mTLS audience accepted by ordinary key parser")
	}
	plain := httptest.NewRequest(http.MethodPost, "http://"+inboundFixtureHost+path, nil)
	plain.Header.Set("Authorization", "Bearer "+inboundFixtureKey)
	plain.Header.Set("X-Client-Cert", "spoof")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, plain)
	if w.Code != 401 {
		t.Fatalf("spoof accepted: %d", w.Code)
	}
	if store.calls.Load() != 1 {
		t.Fatalf("unexpected downstream admissions: %d", store.calls.Load())
	}
}

func TestInboundMTLSDevSeparatePublicPortAndSNI(t *testing.T) {
	ca, signer := inboundTestCA(t)
	serverPair := inboundTestLeaf(t, ca, signer, true, 2)
	clientPair := inboundTestLeaf(t, ca, signer, false, 3)
	roots := x509.NewCertPool()
	roots.AddCert(ca)
	cfg, err := inboundMTLSTLSConfig(inboundFixtureHost, serverPair, roots)
	if err != nil {
		t.Fatal(err)
	}
	fingerprint := sha256.Sum256(clientPair.Certificate[0])
	token := sha256.Sum256([]byte(inboundFixtureKey))
	store := &inboundMTLSFixtureStore{rawPayload: `{}`}
	handler := inboundMTLSGateAtPort(inboundFixtureHost, "8443",
		func(_ context.Context, cert, external [32]byte) (boundMTLSIdentity, error) {
			if cert != fingerprint || external != token {
				return boundMTLSIdentity{}, errAuthorization
			}
			return boundMTLSIdentity{external: external, certificate: cert, internal: fixtureInternal, project: inboundFixtureProject, environment: "production"}, nil
		}, (api{publicV2API: true, writes: store}).routes())
	server := httptest.NewUnstartedServer(handler)
	server.TLS = cfg
	server.StartTLS()
	defer server.Close()
	send := func(host, sni string) (int, error) {
		t.Helper()
		transport := &http.Transport{TLSClientConfig: &tls.Config{
			RootCAs: roots, ServerName: sni, Certificates: []tls.Certificate{clientPair},
			MinVersion: tls.VersionTLS12,
		}}
		defer transport.CloseIdleConnections()
		client := &http.Client{Transport: transport, Timeout: 3 * time.Second}
		req, err := http.NewRequest(http.MethodPost, server.URL+"/api/v2/events/", strings.NewReader(`{"endpoint":"10000000-0000-4000-8000-000000000002","event_type":"fixture","payload":{}}`))
		if err != nil {
			t.Fatal(err)
		}
		req.Host = host
		req.Header.Set("Authorization", "Bearer "+inboundFixtureKey)
		response, err := client.Do(req)
		if err != nil {
			return 0, err
		}
		defer response.Body.Close()
		return response.StatusCode, nil
	}
	if _, err := send(inboundFixtureHost+":8443", "api-dev.hookstride.com"); err == nil {
		t.Fatal("ordinary SNI reached dedicated TLS")
	}
	for _, host := range []string{"127.0.0.1:8443", "api-dev.hookstride.com:8443", inboundFixtureHost, inboundFixtureHost + ":443"} {
		if status, err := send(host, inboundFixtureHost); err != nil || status != 404 {
			t.Fatalf("unrelated host or port accepted: %d %v", status, err)
		}
	}
	if status, err := send(inboundFixtureHost+":8443", inboundFixtureHost); err != nil || status != 201 {
		t.Fatalf("exact dedicated dev authority failed: %d %v", status, err)
	}
	if store.calls.Load() != 1 {
		t.Fatal("unrelated host/SNI/port reached admission")
	}
}

func TestInboundMTLSCertificateRenewal(t *testing.T) {
	ca, signer := inboundTestCA(t)
	first := inboundTestLeaf(t, ca, signer, true, 1)
	next := inboundTestLeaf(t, ca, signer, true, 2)
	cfg, err := inboundMTLSTLSConfig(inboundFixtureHost, first, x509.NewCertPool())
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	write := func(name, kind string, raw []byte) {
		if err := os.WriteFile(dir+name, pem.EncodeToMemory(&pem.Block{Type: kind, Bytes: raw}), 0600); err != nil {
			t.Fatal(err)
		}
	}
	key, err := x509.MarshalPKCS8PrivateKey(next.PrivateKey)
	if err != nil {
		t.Fatal(err)
	}
	write("/cert", "CERTIFICATE", first.Certificate[0])
	write("/key", "PRIVATE KEY", key)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	watchServerPair(ctx, cfg, inboundFixtureHost, dir+"/cert", dir+"/key", 5*time.Millisecond)
	time.Sleep(25 * time.Millisecond)
	got, _ := cfg.GetCertificate(nil)
	if string(got.Certificate[0]) != string(first.Certificate[0]) {
		t.Fatal("mismatched pair accepted")
	}
	write("/cert", "CERTIFICATE", next.Certificate[0])
	until := time.Now().Add(2 * time.Second)
	for time.Now().Before(until) {
		got, _ = cfg.GetCertificate(nil)
		if string(got.Certificate[0]) == string(next.Certificate[0]) && cfg.ClientAuth == tls.RequireAndVerifyClientCert {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	t.Fatal("new server certificate was not loaded")
}
