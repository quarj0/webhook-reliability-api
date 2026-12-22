package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"regexp"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

var (
	errMTLSInboundConfig  = errors.New("invalid isolated mutual TLS ingress configuration")
	mtlsDedicatedHostname = regexp.MustCompile(`^mtls(?:-dev)?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$`)
)

type boundMTLSLookup func(context.Context, [32]byte, [32]byte) (boundMTLSIdentity, error)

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

// A dedicated TLS listener can only reach the existing v2 write handlers,
// never provider ingestion, legacy endpoints, history or the control plane.
// Trust only net/http's TLS state, never any public certificate or project
// header. The current DB authorization check independently binds the key to
// the verified certificate grant's canonical project and scope.
func inboundMTLSGate(host string, lookup boundMTLSLookup, next http.Handler) http.Handler {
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
		digest, ok := inboundMTLSExternalDigest(r)
		if !ok {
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
		identity, err := lookup(r.Context(), sha256.Sum256(leaf.Raw), digest)
		if err != nil {
			writeStoreError(w, err)
			return
		}
		// Only this verified TLS gate can create this typed context. Public
		// headers cannot select an internal key or provide a generation.
		// Every actual mutation locks and validates the binding again.
		next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), boundMTLSContextKey{}, identity)))
	})
}

func inboundMTLSTLSConfig(host string, pair tls.Certificate, roots *x509.CertPool) (*tls.Config, error) {
	if !mtlsDedicatedHostname.MatchString(host) || len(host) > 253 || roots == nil ||
		len(pair.Certificate) == 0 || pair.PrivateKey == nil {
		return nil, errMTLSInboundConfig
	}
	leaf, err := x509.ParseCertificate(pair.Certificate[0])
	if err != nil || leaf.VerifyHostname(host) != nil || time.Now().Before(leaf.NotBefore) ||
		!time.Now().Before(leaf.NotAfter) {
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

func productionMTLSDBTLS(cfg *pgxpool.Config) bool {
	connection := cfg.ConnConfig
	tls := connection.TLSConfig
	return tls != nil && !tls.InsecureSkipVerify && tls.ServerName == connection.Host &&
		tls.ServerName != "" && len(connection.Fallbacks) == 0
}

func inboundMTLSServiceTargetReady(ctx context.Context, pool *pgxpool.Pool, target string) bool {
	var ready bool
	return pool.QueryRow(ctx, "SELECT hookstride_data.mtls_service_target_ready($1::uuid)", target).
		Scan(&ready) == nil && ready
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

	authDSN := os.Getenv("HOOKSTRIDE_GO_MTLS_AUTH_DATABASE_URL")
	if authDSN == "" || authDSN == dsn {
		log.Fatal(errMTLSInboundConfig)
	}
	writePool, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	readPool, err := pgxpool.ParseConfig(authDSN)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	writeCfg, readCfg := writePool.ConnConfig, readPool.ConnConfig
	if writeCfg.User == readCfg.User || writeCfg.Database != readCfg.Database ||
		writeCfg.Host != readCfg.Host || writeCfg.Port != readCfg.Port {
		log.Fatal(errMTLSInboundConfig)
	}
	if writeCfg.Database == "hookstride" {
		if !productionMTLSDBTLS(writePool) || !productionMTLSDBTLS(readPool) {
			log.Fatal(errMTLSInboundConfig)
		}
	} else if writeCfg.Database != "hookstride_go_staging" {
		log.Fatal(errMTLSInboundConfig)
	}
	writer := newRuntimePool(startup, writePool, 12, "")
	defer writer.Close()
	reader := newRuntimePool(startup, readPool, 8, "")
	defer reader.Close()
	if err := writer.Ping(startup); err != nil {
		log.Fatal("mutual TLS intake database unavailable")
	}
	if err := reader.Ping(startup); err != nil {
		log.Fatal("mutual TLS authorization database unavailable")
	}
	// The production service must prove each actual scoped connection sees
	// the same pinned database; configuration strings alone cannot do so.
	if writeCfg.Database == "hookstride" {
		target := os.Getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID")
		if host != "mtls.hookstride.com" || !uuidPattern.MatchString(target) ||
			!inboundMTLSServiceTargetReady(startup, reader, target) ||
			!inboundMTLSServiceTargetReady(startup, writer, target) {
			log.Fatal(errMTLSInboundConfig)
		}
	}
	const lookupSignature = "hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)"
	var restricted bool
	if err := reader.QueryRow(startup, `
		SELECT current_user=session_user AND has_function_privilege(current_user,$1,'EXECUTE')
		  AND NOT has_table_privilege(current_user,'hookstride_data.inbound_mtls_keys','SELECT')
		  AND NOT has_table_privilege(current_user,'hookstride_data.api_keys','SELECT')
		  AND NOT has_table_privilege(current_user,'hookstride_data.projects','SELECT')
		  AND NOT has_table_privilege(current_user,'hookstride_data.events','INSERT')
	`, lookupSignature).Scan(&restricted); err != nil || !restricted {
		log.Fatal(errMTLSInboundConfig)
	}
	if err := writer.QueryRow(startup, `
		SELECT current_user=session_user AND has_function_privilege(current_user,$1,'EXECUTE')
	`, lookupSignature).Scan(&restricted); err != nil || !restricted {
		log.Fatal(errMTLSInboundConfig)
	}
	store := postgresStore{reader}
	admission := newRuntimeAdmission(postgresStore{writer}, true)
	admission.fair = &fairWriter{capacity: 12, maxWaiting: 32}
	admission.enableBoundedLocalWait()
	admission.rateRetryAfter = "1"
	admission.rate = func(ctx context.Context, project string) (bool, error) {
		return (postgresStore{writer}).takeProjectToken(ctx, project, 100*time.Millisecond, 60)
	}
	apiHandler := api{
		publicV2API: true,
		writes:      postgresStore{writer},
		admission:   admission,
	}.routes()
	srv := &http.Server{
		Addr: listen, TLSConfig: tlsConfig, Handler: inboundMTLSGate(
			host, store.boundMTLSLookup, apiHandler,
		),
		ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 8 * time.Second,
		WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16 * 1024,
		// TLS/proxy/configuration errors may contain certificate identities or
		// caller-controlled text. Keep connection diagnostics private.
		ErrorLog: log.New(io.Discard, "", 0),
	}
	// Bind the real TLS server socket before publishing readiness. The presence
	// pulse is informational and cannot authorize intake. A missing grant or
	// old schema leaves status unverified without changing TLS authentication.
	listener, err := net.Listen("tcp", listen)
	if err != nil {
		log.Fatal("isolated mutual TLS ingestion listener failed")
	}
	defer listener.Close()
	leaf, err := x509.ParseCertificate(pair.Certificate[0])
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	presenceCtx, stopPresence := context.WithCancel(ctx)
	defer stopPresence()
	go func() {
		ticker := time.NewTicker(15 * time.Second)
		defer ticker.Stop()
		for {
			if time.Now().Before(leaf.NotAfter) {
				pulse, cancel := context.WithTimeout(presenceCtx, 2*time.Second)
				var recorded bool
				_ = reader.QueryRow(pulse, `SELECT hookstride_data.record_mtls_listener_presence($1,$2,$3)`,
					writeCfg.User, host, leaf.NotAfter).Scan(&recorded)
				cancel()
			}
			select {
			case <-presenceCtx.Done():
				return
			case <-ticker.C:
			}
		}
	}()
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = srv.Shutdown(shutdown)
	}()
	log.Print("isolated mutual TLS ingestion starting")
	if err = srv.ServeTLS(listener, "", ""); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal("isolated mutual TLS ingestion listener failed")
	}
	<-stopped
}
