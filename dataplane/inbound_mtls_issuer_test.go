package main

import (
	"bytes"
	"crypto"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"
)

const issuerFixtureWorkspace = "10000000-0000-4000-8000-000000000010"
const issuerFixtureAuthority = "10000000-0000-4000-8000-000000000011"
const issuerFixtureEpoch = "10000000-0000-4000-8000-000000000012"
const issuerFixtureRequest = "10000000-0000-4000-8000-000000000013"

func issuerTestCommand(t *testing.T, workspace, project string) (mtlsIssuerCommand, *ecdsa.PrivateKey) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	csr, err := x509.CreateCertificateRequest(rand.Reader, &x509.CertificateRequest{
		Subject: pkix.Name{CommonName: "untrusted caller-controlled subject"},
	}, key)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	return mtlsIssuerCommand{
		AuthorityEpoch: issuerFixtureEpoch, AuthorityID: issuerFixtureAuthority,
		AuthorityKind: "subscription", CSRDER: base64.RawURLEncoding.EncodeToString(csr),
		ExpiresAt: now.Add(30 * time.Minute).Unix(), IssuedAt: now.Unix(),
		ProjectID: project, RequestID: issuerFixtureRequest, WorkspaceID: workspace,
	}, key
}

func issueTestHTTP(t *testing.T, server *httptest.Server, signer ed25519.PrivateKey,
	command mtlsIssuerCommand, status int) []byte {
	t.Helper()
	body, _ := json.Marshal(command)
	signature := ed25519.Sign(signer, append([]byte(mtlsIssuerDomain), body...))
	req, err := http.NewRequest(http.MethodPost, server.URL+mtlsIssuerPath, bytes.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	req.Host = mtlsIssuerHost
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Hookstride-Issuer-Authorization", base64.RawURLEncoding.EncodeToString(signature))
	resp, err := server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != status {
		t.Fatalf("got issuer %d, want %d", resp.StatusCode, status)
	}
	result, err := io.ReadAll(io.LimitReader(resp.Body, 16*1024))
	if err != nil {
		t.Fatal(err)
	}
	return result
}

func issuerTestReplay(t *testing.T) *mtlsIssuerReplay {
	t.Helper()
	path := t.TempDir()
	if err := os.Chmod(path, 0700); err != nil {
		t.Fatal(err)
	}
	replay, err := openMTLSIssuerReplay(path)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(replay.close)
	return replay
}

func TestManagedMTLSIssuerReplaySurvivesRestart(t *testing.T) {
	path := t.TempDir()
	if err := os.Chmod(path, 0700); err != nil {
		t.Fatal(err)
	}
	ca, caKey := inboundTestCA(t)
	verifier, authorizer, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	command, _ := issuerTestCommand(t, issuerFixtureWorkspace, inboundFixtureProject)
	replay, err := openMTLSIssuerReplay(path)
	if err != nil {
		t.Fatal(err)
	}
	issuer, err := newManagedMTLSIssuer(ca, caKey, verifier, replay)
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(issuer)
	issueTestHTTP(t, server, authorizer, command, 201)
	if overlapping, err := openMTLSIssuerReplay(path); err == nil {
		overlapping.close()
		t.Fatal("overlapping issuer instance acquired the same replay store")
	}
	server.Close()
	replay.close()
	reopened, err := openMTLSIssuerReplay(path)
	if err != nil {
		t.Fatal(err)
	}
	defer reopened.close()
	restarted, err := newManagedMTLSIssuer(ca, caKey, verifier, reopened)
	if err != nil {
		t.Fatal(err)
	}
	second := httptest.NewServer(restarted)
	defer second.Close()
	issueTestHTTP(t, second, authorizer, command, 503)
	command.RequestID = "10000000-0000-4000-8000-000000000014"
	issueTestHTTP(t, second, authorizer, command, 201)
}

func managedFixtureLeaf(t *testing.T, ca *x509.Certificate, signer crypto.Signer, workspace, project string) tls.Certificate {
	t.Helper()
	verifier, authorizer, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	replay := issuerTestReplay(t)
	issuer, err := newManagedMTLSIssuer(ca, signer, verifier, replay)
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(issuer)
	t.Cleanup(server.Close)
	command, key := issuerTestCommand(t, workspace, project)
	result := issueTestHTTP(t, server, authorizer, command, 201)
	var receipt map[string]string
	if err := json.Unmarshal(result, &receipt); err != nil || len(receipt) != 1 {
		t.Fatal("invalid public issuer receipt")
	}
	block, rest := pem.Decode([]byte(receipt["certificate_pem"]))
	if block == nil || len(rest) != 0 {
		t.Fatal("invalid issued certificate")
	}
	return tls.Certificate{Certificate: [][]byte{block.Bytes}, PrivateKey: key}
}

func TestManagedMTLSIssuerSignedCSRContract(t *testing.T) {
	ca, caKey := inboundTestCA(t)
	verifier, authorizer, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	_, wrong, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	replay := issuerTestReplay(t)
	issuer, err := newManagedMTLSIssuer(ca, caKey, verifier, replay)
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(issuer)
	defer server.Close()
	command, key := issuerTestCommand(t, issuerFixtureWorkspace, inboundFixtureProject)
	issueTestHTTP(t, server, wrong, command, 401)
	bad := command
	bad.AuthorityEpoch = ""
	issueTestHTTP(t, server, authorizer, bad, 400)
	bad = command
	bad.IssuedAt -= 60
	issueTestHTTP(t, server, authorizer, bad, 400)
	bad = command
	bad.ExpiresAt += 31 * 86400
	issueTestHTTP(t, server, authorizer, bad, 400)
	bad = command
	bad.CSRDER = "not-a-csr"
	issueTestHTTP(t, server, authorizer, bad, 400)
	extra, err := x509.CreateCertificateRequest(rand.Reader, &x509.CertificateRequest{
		DNSNames: []string{"unauthorized.example.com"},
	}, key)
	if err != nil {
		t.Fatal(err)
	}
	bad = command
	bad.CSRDER = base64.RawURLEncoding.EncodeToString(extra)
	issueTestHTTP(t, server, authorizer, bad, 400)
	// The fixture CA expires in one hour; use a shorter lifetime.
	command.ExpiresAt = time.Now().Add(30 * time.Minute).Unix()
	result := issueTestHTTP(t, server, authorizer, command, 201)
	issueTestHTTP(t, server, authorizer, command, 503)
	var receipt map[string]string
	if err := json.Unmarshal(result, &receipt); err != nil || len(receipt) != 1 {
		t.Fatal("invalid issuer receipt")
	}
	block, _ := pem.Decode([]byte(receipt["certificate_pem"]))
	if block == nil {
		t.Fatal("no public leaf")
	}
	cert, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	actual, _ := x509.MarshalPKIXPublicKey(cert.PublicKey)
	expected, _ := x509.MarshalPKIXPublicKey(key.Public())
	if !bytes.Equal(actual, expected) || cert.CheckSignatureFrom(ca) != nil ||
		cert.IsCA || cert.KeyUsage != x509.KeyUsageDigitalSignature ||
		len(cert.ExtKeyUsage) != 1 || cert.ExtKeyUsage[0] != x509.ExtKeyUsageClientAuth ||
		cert.Subject.CommonName != command.RequestID || len(cert.DNSNames) != 0 ||
		cert.NotAfter.Unix() != command.ExpiresAt {
		t.Fatal("issuer did not return scoped client-only public leaf")
	}
	got := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodPost, "http://public.example.com"+mtlsIssuerPath, nil)
	issuer.ServeHTTP(got, req)
	if got.Code != 404 {
		t.Fatal("public host could reach private issuer")
	}
}
