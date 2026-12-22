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
	"math/big"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestInboundMTLSProductionDatabaseRequiresVerifiedTLS(t *testing.T) {
	for _, tc := range []struct {
		dsn  string
		want bool
	}{
		{"host=verified.example.test dbname=hookstride sslmode=verify-full", true},
		{"host=verified.example.test dbname=hookstride sslmode=verify-ca", false},
		{"host=verified.example.test dbname=hookstride sslmode=require", false},
		{"host=verified.example.test dbname=hookstride sslmode=disable", false},
		{"host=verified.example.test,other.example.test dbname=hookstride sslmode=verify-full", false},
	} {
		config, err := pgxpool.ParseConfig(tc.dsn)
		if err != nil || productionMTLSDBTLS(config) != tc.want {
			t.Fatalf("unexpected production connection policy for %q: %v", tc.dsn, err)
		}
	}
}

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
	calls atomic.Int32
}

func (s *inboundMTLSFixtureStore) accept(_ context.Context, key [32]byte, input acceptance) ([]event, bool, error) {
	if key != fixtureInternal || len(input.Deliveries) != 1 {
		return nil, false, errAuthorization
	}
	s.calls.Add(1)
	return []event{{ID: inboundFixtureProject, Endpoint: input.Deliveries[0].Endpoint, Type: input.Deliveries[0].Type, Status: "pending"}}, false, nil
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
	store := &inboundMTLSFixtureStore{}
	var scopeActive atomic.Bool
	scopeActive.Store(true)
	handler := inboundMTLSGate(inboundFixtureHost, func(_ context.Context, cert, external [32]byte) (boundMTLSIdentity, error) {
		if !scopeActive.Load() || cert != fingerprint || external != key {
			return boundMTLSIdentity{}, errAuthorization
		}
		return boundMTLSIdentity{external: external, certificate: cert, internal: fixtureInternal, project: inboundFixtureProject, environment: "production"}, nil
	}, (api{publicV2API: true, writes: store}).routes())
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
		req, err := http.NewRequest(http.MethodPost, srv.URL+path, strings.NewReader(`{"endpoint":"10000000-0000-4000-8000-000000000002","event_type":"fixture","payload":{}}`))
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

func TestInboundMTLSListenerRejectsWrongServerIdentity(t *testing.T) {
	ca, signer := inboundTestCA(t)
	roots := x509.NewCertPool()
	roots.AddCert(ca)
	serverPair := inboundTestLeaf(t, ca, signer, true, 91)
	if _, err := inboundMTLSTLSConfig("mtls-dev.other.example.com", serverPair, roots); err == nil {
		t.Fatal("server certificate must verify exact configured SNI")
	}
	clientPair := inboundTestLeaf(t, ca, signer, false, 92)
	if _, err := inboundMTLSTLSConfig(inboundFixtureHost, clientPair, roots); err == nil {
		t.Fatal("client-only certificate must not identify the listener")
	}
}
