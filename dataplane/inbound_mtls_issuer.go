package main

import (
	"bytes"
	"context"
	"crypto"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"log"
	"math/big"
	"net/http"
	"os"
	"os/signal"
	"regexp"
	"sync"
	"syscall"
	"time"
)

const mtlsIssuerPath = "/private/v1/client-certificates"
const mtlsIssuerHost = "hookstride-mtls-issuer:8094"
const mtlsIssuerDomain = "hookstride:mtls-client-issuer:v1\x00"

var mtlsIssuerUUID = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)

type mtlsIssuerCommand struct {
	AuthorityEpoch string `json:"authority_epoch"`
	AuthorityID    string `json:"authority_id"`
	AuthorityKind  string `json:"authority_kind"`
	CSRDER         string `json:"csr_der"`
	ExpiresAt      int64  `json:"expires_at"`
	IssuedAt       int64  `json:"issued_at"`
	ProjectID      string `json:"project_id"`
	RequestID      string `json:"request_id"`
	WorkspaceID    string `json:"workspace_id"`
}

type mtlsManagedIssuer struct {
	ca       *x509.Certificate
	key      crypto.Signer
	verifier ed25519.PublicKey
	mu       sync.Mutex
	seen     map[string]int64
	slots    chan struct{}
}

func validMTLSIssuerKey(key crypto.PublicKey) bool {
	switch typed := key.(type) {
	case *rsa.PublicKey:
		return typed.N.BitLen() >= 2048 && typed.N.BitLen() <= 4096
	case *ecdsa.PublicKey:
		return typed.Curve == elliptic.P256() || typed.Curve == elliptic.P384() || typed.Curve == elliptic.P521()
	case ed25519.PublicKey:
		return len(typed) == ed25519.PublicKeySize
	default:
		return false
	}
}

func newManagedMTLSIssuer(ca *x509.Certificate, signer crypto.Signer, verifier ed25519.PublicKey) (*mtlsManagedIssuer, error) {
	now := time.Now()
	if ca == nil || signer == nil || len(verifier) != ed25519.PublicKeySize ||
		!ca.BasicConstraintsValid || !ca.IsCA || ca.KeyUsage&x509.KeyUsageCertSign == 0 ||
		now.Before(ca.NotBefore) || !now.Before(ca.NotAfter) {
		return nil, errors.New("invalid managed client CA")
	}
	want, err := x509.MarshalPKIXPublicKey(ca.PublicKey)
	if err != nil {
		return nil, errors.New("invalid managed client CA")
	}
	actual, err := x509.MarshalPKIXPublicKey(signer.Public())
	if err != nil || !bytes.Equal(want, actual) || !validMTLSIssuerKey(signer.Public()) {
		return nil, errors.New("invalid managed client CA")
	}
	return &mtlsManagedIssuer{
		ca: ca, key: signer, verifier: verifier, seen: make(map[string]int64),
		slots: make(chan struct{}, 8),
	}, nil
}

func (issuer *mtlsManagedIssuer) claim(requestID string, issued int64, now time.Time) bool {
	issuer.mu.Lock()
	defer issuer.mu.Unlock()
	for id, deadline := range issuer.seen {
		if deadline < now.Unix() {
			delete(issuer.seen, id)
		}
	}
	if _, exists := issuer.seen[requestID]; exists || len(issuer.seen) >= 1024 {
		return false
	}
	issuer.seen[requestID] = issued + 15
	return true
}

func parseMTLSIssuerCommand(body []byte, now time.Time) (mtlsIssuerCommand, *x509.CertificateRequest, error) {
	var command mtlsIssuerCommand
	bad := errors.New("invalid managed client certificate request")
	if err := json.Unmarshal(body, &command); err != nil {
		return command, nil, bad
	}
	canonical, err := json.Marshal(command)
	if err != nil || !bytes.Equal(canonical, body) {
		return command, nil, bad
	}
	for _, id := range []string{command.AuthorityID, command.ProjectID, command.RequestID, command.WorkspaceID} {
		if !mtlsIssuerUUID.MatchString(id) || id == "00000000-0000-0000-0000-000000000000" {
			return command, nil, bad
		}
	}
	if !((command.AuthorityKind == "subscription" && mtlsIssuerUUID.MatchString(command.AuthorityEpoch) &&
		command.AuthorityEpoch != "00000000-0000-0000-0000-000000000000") ||
		(command.AuthorityKind == "contract" && command.AuthorityEpoch == "")) {
		return command, nil, bad
	}
	if command.IssuedAt < now.Unix()-15 || command.IssuedAt > now.Unix()+2 ||
		command.ExpiresAt <= now.Unix()+60 || command.ExpiresAt > now.Unix()+30*86400 {
		return command, nil, bad
	}
	der, err := base64.RawURLEncoding.DecodeString(command.CSRDER)
	if err != nil || len(der) == 0 || len(der) > 12*1024 ||
		base64.RawURLEncoding.EncodeToString(der) != command.CSRDER {
		return command, nil, bad
	}
	csr, err := x509.ParseCertificateRequest(der)
	if err != nil || csr.CheckSignature() != nil ||
		!validMTLSIssuerKey(csr.PublicKey) || len(csr.Extensions) != 0 {
		return command, nil, bad
	}
	return command, csr, nil
}

func (issuer *mtlsManagedIssuer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Hookstride-MTLS-Issuer", "v1")
	w.Header().Set("Content-Type", "application/json")
	if r.Host != mtlsIssuerHost || r.Method != http.MethodPost || r.URL.Path != mtlsIssuerPath ||
		r.URL.EscapedPath() != mtlsIssuerPath || r.URL.RawQuery != "" || r.URL.ForceQuery {
		http.Error(w, "endpoint unavailable", http.StatusNotFound)
		return
	}
	select {
	case issuer.slots <- struct{}{}:
		defer func() { <-issuer.slots }()
	default:
		http.Error(w, "issuer unavailable", http.StatusServiceUnavailable)
		return
	}
	signatures := r.Header.Values("X-Hookstride-Issuer-Authorization")
	if len(signatures) != 1 || r.Header.Get("Content-Type") != "application/json" ||
		r.Header.Get("Content-Encoding") != "" {
		http.Error(w, "authorization unavailable", http.StatusUnauthorized)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 24*1024))
	signature, sigErr := base64.RawURLEncoding.DecodeString(signatures[0])
	if err != nil || sigErr != nil || len(signature) != ed25519.SignatureSize ||
		base64.RawURLEncoding.EncodeToString(signature) != signatures[0] ||
		!ed25519.Verify(issuer.verifier, append([]byte(mtlsIssuerDomain), body...), signature) {
		http.Error(w, "authorization unavailable", http.StatusUnauthorized)
		return
	}
	now := time.Now()
	command, csr, err := parseMTLSIssuerCommand(body, now)
	if err != nil {
		http.Error(w, "invalid public certificate request", http.StatusBadRequest)
		return
	}
	expires := time.Unix(command.ExpiresAt, 0)
	if now.Before(issuer.ca.NotBefore) || expires.After(issuer.ca.NotAfter) ||
		!issuer.claim(command.RequestID, command.IssuedAt, now) {
		http.Error(w, "issuer unavailable", http.StatusServiceUnavailable)
		return
	}
	serial, err := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 159))
	if err != nil || serial.Sign() == 0 {
		http.Error(w, "issuer unavailable", http.StatusServiceUnavailable)
		return
	}
	notBefore := now.Add(-30 * time.Second)
	if notBefore.Before(issuer.ca.NotBefore) {
		notBefore = issuer.ca.NotBefore
	}
	// Never copy requester-controlled extensions, names, SANs, or key usages.
	template := &x509.Certificate{
		SerialNumber: serial,
		Subject: pkix.Name{CommonName: command.RequestID},
		NotBefore: notBefore, NotAfter: expires,
		BasicConstraintsValid: true, IsCA: false,
		KeyUsage: x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth},
	}
	der, err := x509.CreateCertificate(rand.Reader, template, issuer.ca, csr.PublicKey, issuer.key)
	if err != nil {
		http.Error(w, "issuer unavailable", http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusCreated)
	_ = json.NewEncoder(w).Encode(map[string]string{
		"certificate_pem": string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})),
	})
}

func runManagedMTLSIssuer() {
	cert, err := readMTLSFile("/run/mtls-issuer/issuer.crt", 64*1024, false)
	if err != nil {
		log.Fatal("managed mTLS issuer unavailable")
	}
	key, err := readMTLSFile("/run/mtls-issuer/issuer.key", 32*1024, true)
	if err != nil {
		log.Fatal("managed mTLS issuer unavailable")
	}
	verifierFile, err := readMTLSFile("/run/mtls-issuer/control-verifier", 128, false)
	if err != nil {
		log.Fatal("managed mTLS issuer unavailable")
	}
	verifier, err := base64.RawURLEncoding.DecodeString(string(bytes.TrimSpace(verifierFile)))
	if err != nil {
		log.Fatal("managed mTLS issuer unavailable")
	}
	pair, err := tls.X509KeyPair(cert, key)
	if err != nil || len(pair.Certificate) != 1 {
		log.Fatal("managed mTLS issuer unavailable")
	}
	ca, err := x509.ParseCertificate(pair.Certificate[0])
	signer, ok := pair.PrivateKey.(crypto.Signer)
	if err != nil || !ok {
		log.Fatal("managed mTLS issuer unavailable")
	}
	issuer, err := newManagedMTLSIssuer(ca, signer, ed25519.PublicKey(verifier))
	if err != nil {
		log.Fatal("managed mTLS issuer unavailable")
	}
	server := &http.Server{
		Addr: "0.0.0.0:8094", Handler: issuer, ReadHeaderTimeout: 2 * time.Second,
		ReadTimeout: 3 * time.Second, WriteTimeout: 3 * time.Second, IdleTimeout: 5 * time.Second,
		MaxHeaderBytes: 4096, ErrorLog: log.New(io.Discard, "", 0),
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	done := make(chan struct{})
	go func() {
		defer close(done)
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = server.Shutdown(shutdown)
	}()
	log.Print("private managed client certificate issuer starting")
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal("managed mTLS issuer unavailable")
	}
	<-done
}
