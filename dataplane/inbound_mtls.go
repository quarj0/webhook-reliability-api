package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"regexp"
	"time"
)

const (
	mtlsBindingFileLimit = 256 * 1024
	mtlsBindingLimit     = 512
	mtlsBindingLifetime  = 5 * time.Minute
)

var (
	errMTLSInboundConfig        = errors.New("invalid isolated mutual TLS ingress configuration")
	errMTLSInboundAuthorization = errors.New("mutual TLS ingress authorization denied")
	mtlsDedicatedHostname       = regexp.MustCompile(`^mtls(?:-dev)?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$`)
)

// A private, operator-projected grant binds one exact verified leaf and API
// key digest to one canonical Go project and environment. Only digests are
// persisted in this file, never raw API keys or customer private keys.
// A missing or stale projection denies the mTLS-only endpoint.
type inboundMTLSBinding struct {
	CertificateFingerprint string    `json:"certificate_fingerprint"`
	KeyDigest              string    `json:"key_digest"`
	Project                string    `json:"project"`
	Environment            string    `json:"environment"`
	ExpiresAt              time.Time `json:"expires_at"`
}

type inboundMTLSProjection struct {
	Version  int                  `json:"version"`
	Bindings []inboundMTLSBinding `json:"bindings"`
}

type inboundMTLSLookup func(context.Context, [32]byte, [32]byte, time.Time) (inboundMTLSBinding, error)
type inboundMTLSAuthorization func(context.Context, [32]byte, string, string) (bool, error)

func readMTLSFile(path string, limit int64, private bool) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, errMTLSInboundConfig
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || (private && info.Mode().Perm()&0077 != 0) {
		return nil, errMTLSInboundConfig
	}
	raw, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(raw)) > limit || len(raw) == 0 {
		return nil, errMTLSInboundConfig
	}
	return raw, nil
}

func parseInboundMTLSProjection(raw []byte, now time.Time) (map[[64]byte]inboundMTLSBinding, error) {
	if len(raw) == 0 || len(raw) > mtlsBindingFileLimit {
		return nil, errMTLSInboundConfig
	}
	var projection inboundMTLSProjection
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if err := decodeOne(decoder, &projection); err != nil || projection.Version != 1 ||
		projection.Bindings == nil || len(projection.Bindings) > mtlsBindingLimit {
		return nil, errMTLSInboundConfig
	}
	bindings := make(map[[64]byte]inboundMTLSBinding, len(projection.Bindings))
	for _, b := range projection.Bindings {
		cert, err := hex.DecodeString(b.CertificateFingerprint)
		if err != nil || len(cert) != 32 || hex.EncodeToString(cert) != b.CertificateFingerprint {
			return nil, errMTLSInboundConfig
		}
		key, err := hex.DecodeString(b.KeyDigest)
		if err != nil || len(key) != 32 || hex.EncodeToString(key) != b.KeyDigest ||
			!uuidPattern.MatchString(b.Project) ||
			b.Environment != "production" || b.ExpiresAt.IsZero() ||
			b.ExpiresAt.After(now.Add(mtlsBindingLifetime)) {
			return nil, errMTLSInboundConfig
		}
		var identity [64]byte
		copy(identity[:32], cert)
		copy(identity[32:], key)
		if _, exists := bindings[identity]; exists {
			return nil, errMTLSInboundConfig
		}
		bindings[identity] = b
	}
	return bindings, nil
}

func newInboundMTLSFileLookup(path string) inboundMTLSLookup {
	return func(_ context.Context, cert, key [32]byte, now time.Time) (inboundMTLSBinding, error) {
		// Re-read the bounded projection every request, including requests on
		// established TLS connections. An atomic file replacement can revoke
		// the binding without waiting for a new TLS handshake.
		raw, err := readMTLSFile(path, mtlsBindingFileLimit, true)
		if err != nil {
			return inboundMTLSBinding{}, err
		}
		bindings, err := parseInboundMTLSProjection(raw, now)
		if err != nil {
			return inboundMTLSBinding{}, err
		}
		var identity [64]byte
		copy(identity[:32], cert[:])
		copy(identity[32:], key[:])
		binding, ok := bindings[identity]
		if !ok || !now.Before(binding.ExpiresAt) {
			return inboundMTLSBinding{}, errMTLSInboundAuthorization
		}
		return binding, nil
	}
}

func (s postgresStore) authorizeInboundMTLSProject(
	ctx context.Context, digest [32]byte, project, environment string,
) (bool, error) {
	var allowed bool
	err := s.db.QueryRow(ctx, `
		SELECT EXISTS (
			SELECT 1 FROM hookstride_data.api_keys k
			JOIN hookstride_data.projects p ON p.id=k.project_id
			WHERE k.digest=$1 AND k.project_id=$2::uuid
			  AND p.environment=$3 AND p.environment='production'
			  AND p.active AND k.revoked_at IS NULL
			  AND (k.expires_at IS NULL OR k.expires_at>statement_timestamp())
			  AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())
			  AND hookstride_data.key_scope_allowed(k.scopes,'events:write')
		)`, digest[:], project, environment).Scan(&allowed)
	return allowed, err
}

// A dedicated TLS listener can only reach the existing v2 write handlers,
// never provider ingestion, legacy endpoints, history or the control plane.
// Trust only net/http's TLS state, never any public certificate or project
// header. The current DB authorization check independently binds the key to
// the verified certificate grant's canonical project and scope.
func inboundMTLSGate(host string, lookup inboundMTLSLookup, authorize inboundMTLSAuthorization, next http.Handler) http.Handler {
	slots := make(chan struct{}, 16)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Hookstride-Data-Plane", "go")
		if (r.Host != host && r.Host != host+":443") ||
			r.Method != http.MethodPost ||
			(r.URL.Path != "/api/v2/events/" && r.URL.Path != "/api/v2/events/fanout/") ||
			r.URL.EscapedPath() != r.URL.Path || r.URL.RawQuery != "" || r.URL.ForceQuery {
			writeError(w, http.StatusNotFound, "endpoint unavailable")
			return
		}
		now := time.Now()
		if r.TLS == nil || !r.TLS.HandshakeComplete || r.TLS.ServerName != host ||
			len(r.TLS.VerifiedChains) == 0 || len(r.TLS.PeerCertificates) == 0 ||
			len(r.TLS.VerifiedChains[0]) == 0 {
			writeError(w, http.StatusUnauthorized, "client authentication required")
			return
		}
		leaf := r.TLS.PeerCertificates[0]
		if !bytes.Equal(leaf.Raw, r.TLS.VerifiedChains[0][0].Raw) ||
			now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) {
			writeError(w, http.StatusUnauthorized, "client authentication required")
			return
		}
		digest, ok := keyDigest(r)
		if !ok || len(r.Header.Values("Authorization")) != 1 {
			writeStoreError(w, errAuthorization)
			return
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			admissionRejected(w, http.StatusServiceUnavailable)
			return
		}
		binding, err := lookup(r.Context(), sha256.Sum256(leaf.Raw), digest, now)
		if errors.Is(err, errMTLSInboundAuthorization) {
			writeStoreError(w, errAuthorization)
			return
		}
		if err != nil {
			writeStoreError(w, err)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		allowed, err := authorize(ctx, digest, binding.Project, binding.Environment)
		cancel()
		if err != nil {
			writeStoreError(w, err)
			return
		}
		if !allowed {
			writeStoreError(w, errAuthorization)
			return
		}
		// Existing handler performs API key / operation / destination
		// authorization again during admission and durable acceptance.
		next.ServeHTTP(w, r)
	})
}

func inboundMTLSTLSConfig(host string, pair tls.Certificate, roots *x509.CertPool) (*tls.Config, error) {
	if !mtlsDedicatedHostname.MatchString(host) || len(host) > 253 || roots == nil ||
		len(pair.Certificate) == 0 || pair.PrivateKey == nil {
		return nil, errMTLSInboundConfig
	}
	return &tls.Config{
		MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{pair},
		ClientCAs: roots, ClientAuth: tls.RequireAndVerifyClientCert,
		GetConfigForClient: func(hello *tls.ClientHelloInfo) (*tls.Config, error) {
			if hello.ServerName != host {
				return nil, errMTLSInboundConfig
			}
			return nil, nil
		},
	}, nil
}

func runInboundMTLSIngress(ctx, startup context.Context, dsn string) {
	host := os.Getenv("HOOKSTRIDE_GO_MTLS_HOSTNAME")
	listen := os.Getenv("HOOKSTRIDE_GO_MTLS_LISTEN_ADDR")
	if listen == "" {
		log.Fatal(errMTLSInboundConfig)
	}
	if _, port, err := net.SplitHostPort(listen); err != nil || port == "" {
		log.Fatal(errMTLSInboundConfig)
	}
	serverPEM, err := readMTLSFile(os.Getenv("HOOKSTRIDE_GO_MTLS_SERVER_CERT_FILE"), 64*1024, false)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	serverKey, err := readMTLSFile(os.Getenv("HOOKSTRIDE_GO_MTLS_SERVER_KEY_FILE"), 32*1024, true)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	pair, err := tls.X509KeyPair(serverPEM, serverKey)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	cas, err := readMTLSFile(os.Getenv("HOOKSTRIDE_GO_MTLS_CLIENT_CA_FILE"), 64*1024, false)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(cas) {
		log.Fatal(errMTLSInboundConfig)
	}
	tlsConfig, err := inboundMTLSTLSConfig(host, pair, roots)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	bindingFile := os.Getenv("HOOKSTRIDE_GO_MTLS_BINDINGS_FILE")
	raw, err := readMTLSFile(bindingFile, mtlsBindingFileLimit, true)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	if _, err = parseInboundMTLSProjection(raw, time.Now()); err != nil {
		log.Fatal(errMTLSInboundConfig)
	}

	writer := openPool(startup, dsn, 12)
	defer writer.Close()
	reader := openPool(startup, dsn, 8)
	defer reader.Close()
	if err := writer.Ping(startup); err != nil {
		log.Fatal("mutual TLS intake database unavailable")
	}
	if err := reader.Ping(startup); err != nil {
		log.Fatal("mutual TLS authorization database unavailable")
	}
	store := postgresStore{reader}
	admission := newRuntimeAdmission(store, true)
	admission.fair = &fairWriter{capacity: 12, maxWaiting: 32}
	admission.enableBoundedLocalWait()
	admission.rateRetryAfter = "1"
	admission.rate = func(ctx context.Context, project string) (bool, error) {
		return (postgresStore{writer}).takeProjectToken(ctx, project, 100*time.Millisecond, 60)
	}
	apiHandler := api{
		publicV2API: true,
		writes:      newGroupedIntake(postgresStore{writer}),
		admission:   admission,
	}.routes()
	srv := &http.Server{
		Addr: listen, TLSConfig: tlsConfig, Handler: inboundMTLSGate(
			host, newInboundMTLSFileLookup(bindingFile), store.authorizeInboundMTLSProject, apiHandler,
		),
		ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 8 * time.Second,
		WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16 * 1024,
		// TLS/proxy/configuration errors may contain certificate identities or
		// caller-controlled text. Keep connection diagnostics private.
		ErrorLog: log.New(io.Discard, "", 0),
	}
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdown)
	}()
	log.Print("isolated mutual TLS ingestion starting")
	if err = srv.ListenAndServeTLS("", ""); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal("isolated mutual TLS ingestion listener failed")
	}
	<-stopped
}
