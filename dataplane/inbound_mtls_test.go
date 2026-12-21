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
	"encoding/hex"
	"encoding/json"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const inboundFixtureHost = "mtls-dev.example.com"
const inboundFixtureProject = "10000000-0000-4000-8000-000000000001"
const inboundFixtureKey = "whrk_local_mtls_fixture"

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
	if key != sha256.Sum256([]byte(inboundFixtureKey)) || len(input.Deliveries) != 1 {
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
	bindingPath := filepath.Join(t.TempDir(), "bindings")
	fingerprint := sha256.Sum256(clientPair.Certificate[0])
	key := sha256.Sum256([]byte(inboundFixtureKey))
	binding := inboundMTLSBinding{CertificateFingerprint: hex.EncodeToString(fingerprint[:]), KeyDigest: hex.EncodeToString(key[:]), Project: inboundFixtureProject, Environment: "production", ExpiresAt: time.Now().Add(time.Minute)}
	publish := func(bindings []inboundMTLSBinding) {
		t.Helper()
		raw, err := json.Marshal(inboundMTLSProjection{Version: 1, Bindings: bindings})
		if err != nil {
			t.Fatal(err)
		}
		if err = os.WriteFile(bindingPath+".tmp", raw, 0600); err != nil {
			t.Fatal(err)
		}
		if err = os.Rename(bindingPath+".tmp", bindingPath); err != nil {
			t.Fatal(err)
		}
	}
	publish([]inboundMTLSBinding{binding})
	store := &inboundMTLSFixtureStore{}
	var scopeActive atomic.Bool
	scopeActive.Store(true)
	handler := inboundMTLSGate(inboundFixtureHost, newInboundMTLSFileLookup(bindingPath), func(_ context.Context, got [32]byte, project, env string) (bool, error) {
		return scopeActive.Load() && got == key && project == inboundFixtureProject && env == "production", nil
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
	publish([]inboundMTLSBinding{})
	assert(valid, path, inboundFixtureKey, 401)
	binding.ExpiresAt = time.Now().Add(-time.Second)
	publish([]inboundMTLSBinding{binding})
	assert(valid, path, inboundFixtureKey, 401)
	binding.ExpiresAt = time.Now().Add(time.Hour)
	publish([]inboundMTLSBinding{binding})
	assert(valid, path, inboundFixtureKey, 503)
	binding.ExpiresAt = time.Now().Add(time.Minute)
	publish([]inboundMTLSBinding{binding, binding})
	assert(valid, path, inboundFixtureKey, 503)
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
