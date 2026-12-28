package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/pem"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"regexp"
	"strings"
	"sync/atomic"
	"time"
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
	return inboundMTLSGateAtPort(host, "443", lookup, next)
}

func inboundMTLSGateAtPort(host, publicPort string, lookup boundMTLSLookup, next http.Handler) http.Handler {
	slots := make(chan struct{}, 16)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Hookstride-Data-Plane", "go")
		if (r.Host != net.JoinHostPort(host, publicPort) && (publicPort != "443" || r.Host != host)) ||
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

// Accept only a bounded operator-managed bundle of currently valid CA
// certificates. A client leaf, private key, or partial PEM must not silently
// become an additional trust anchor.
func inboundMTLSClientRoots(raw []byte, now time.Time) (*x509.CertPool, error) {
	roots := x509.NewCertPool()
	count := 0
	for remaining := bytes.TrimSpace(raw); len(remaining) > 0; {
		if count >= 64 || !bytes.HasPrefix(remaining, []byte("-----BEGIN CERTIFICATE-----")) {
			return nil, errMTLSInboundConfig
		}
		endMarker := []byte("-----END CERTIFICATE-----")
		end := bytes.Index(remaining, endMarker)
		if end < 0 {
			return nil, errMTLSInboundConfig
		}
		end += len(endMarker)
		encoded, rest := remaining[:end], remaining[end:]
		if bytes.Count(encoded, []byte("-----BEGIN CERTIFICATE-----")) != 1 {
			return nil, errMTLSInboundConfig
		}
		block, unparsed := pem.Decode(encoded)
		if block == nil || block.Type != "CERTIFICATE" || len(block.Headers) != 0 ||
			len(bytes.TrimSpace(unparsed)) != 0 {
			return nil, errMTLSInboundConfig
		}
		cert, err := x509.ParseCertificate(block.Bytes)
		if err != nil || !cert.BasicConstraintsValid || !cert.IsCA ||
			cert.KeyUsage&x509.KeyUsageCertSign == 0 ||
			now.Before(cert.NotBefore) || !now.Before(cert.NotAfter) {
			return nil, errMTLSInboundConfig
		}
		roots.AddCert(cert)
		count++
		remaining = bytes.TrimSpace(rest)
	}
	if count == 0 {
		return nil, errMTLSInboundConfig
	}
	return roots, nil
}

func inboundMTLSTLSConfig(host string, pair tls.Certificate, roots *x509.CertPool) (*tls.Config, error) {
	if !mtlsDedicatedHostname.MatchString(host) || len(host) > 253 || roots == nil ||
		len(pair.Certificate) == 0 || pair.PrivateKey == nil {
		return nil, errMTLSInboundConfig
	}
	leaf, err := x509.ParseCertificate(pair.Certificate[0])
	now := time.Now()
	if err != nil || leaf.IsCA || leaf.VerifyHostname(host) != nil ||
		now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) {
		return nil, errMTLSInboundConfig
	}
	serverAuth := false
	for _, usage := range leaf.ExtKeyUsage {
		serverAuth = serverAuth || usage == x509.ExtKeyUsageServerAuth
	}
	if !serverAuth {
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

func checkedMTLSReadinessAddress(ips []net.IPAddr, local []net.Addr) (string, error) {
	if len(ips) != 1 || !ips[0].IP.IsPrivate() || ips[0].IP.IsLoopback() {
		return "", errMTLSInboundConfig
	}
	for _, address := range local {
		ip, _, err := net.ParseCIDR(address.String())
		if err == nil && ip.Equal(ips[0].IP) {
			return net.JoinHostPort(ip.String(), "8095"), nil
		}
	}
	return "", errMTLSInboundConfig
}

func privateMTLSReadinessAddress(ctx context.Context) (string, error) {
	ips, err := net.DefaultResolver.LookupIPAddr(ctx, "hookstride-mtls-readiness")
	if err != nil {
		return "", errMTLSInboundConfig
	}
	local, err := net.InterfaceAddrs()
	if err != nil {
		return "", errMTLSInboundConfig
	}
	return checkedMTLSReadinessAddress(ips, local)
}

func mtlsEdgeWitness(instance string, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Hookstride-MTLS-Edge-Instance", instance)
		next.ServeHTTP(w, r)
	})
}

// Keep the last validated pair across renewal and transient partial writes.
// Listener trust roots and client authentication policy never change here.
func watchServerPair(ctx context.Context, config *tls.Config, host, certPath, keyPath string, interval time.Duration) {
	var current atomic.Pointer[tls.Certificate]
	current.Store(&config.Certificates[0])
	config.Certificates = nil
	config.GetCertificate = func(*tls.ClientHelloInfo) (*tls.Certificate, error) {
		return current.Load(), nil
	}
	go func() {
		tick := time.NewTicker(interval)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				cert, err := readMTLSFile(certPath, 64*1024, false)
				if err != nil {
					continue
				}
				key, err := readMTLSFile(keyPath, 32*1024, true)
				if err != nil {
					continue
				}
				next, err := tls.X509KeyPair(cert, key)
				if err != nil {
					continue
				}
				if _, err = inboundMTLSTLSConfig(host, next, config.ClientCAs); err == nil {
					current.Store(&next)
				}
			}
		}
	}()
}

func runInboundMTLSIngress(ctx, startup context.Context, dsn string) {
	host := os.Getenv("HOOKSTRIDE_GO_MTLS_HOSTNAME")
	publicPort := os.Getenv("HOOKSTRIDE_GO_MTLS_PUBLIC_PORT")
	// Dedicated DEV rehearsal uses a separate public TCP entrypoint. Production
	// clean 443 requires separately proven ordinary-origin firewall isolation.
	if (strings.HasPrefix(host, "mtls-dev.") && publicPort != "8443") ||
		(strings.HasPrefix(host, "mtls.") && publicPort != "443") ||
		!mtlsDedicatedHostname.MatchString(host) {
		log.Fatal(errMTLSInboundConfig)
	}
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
	roots, err := inboundMTLSClientRoots(cas, time.Now())
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	tlsConfig, err := inboundMTLSTLSConfig(host, pair, roots)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}

	watchServerPair(ctx, tlsConfig, host, os.Getenv("HOOKSTRIDE_GO_MTLS_SERVER_CERT_FILE"),
		os.Getenv("HOOKSTRIDE_GO_MTLS_SERVER_KEY_FILE"), time.Minute)
	authDSN := os.Getenv("HOOKSTRIDE_GO_MTLS_AUTH_DATABASE_URL")
	if authDSN == "" || authDSN == dsn {
		log.Fatal(errMTLSInboundConfig)
	}
	writer := openPool(startup, dsn, 12)
	defer writer.Close()
	reader := openPool(startup, authDSN, 8)
	defer reader.Close()
	if err := writer.Ping(startup); err != nil {
		log.Fatal("mutual TLS intake database unavailable")
	}
	if err := reader.Ping(startup); err != nil {
		log.Fatal("mutual TLS authorization database unavailable")
	}
	writeCfg, readCfg := writer.Config().ConnConfig, reader.Config().ConnConfig
	if writeCfg.User == readCfg.User || writeCfg.Database != readCfg.Database ||
		writeCfg.Host != readCfg.Host || writeCfg.Port != readCfg.Port {
		log.Fatal(errMTLSInboundConfig)
	}
	versioned, err := useVersionedMTLSListener(startup, writer, reader)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	var writes ingressStore
	var admission *projectAdmission
	var lookup boundMTLSLookup
	var readinessResolver mtlsReadinessResolver
	var readinessResolverV2 mtlsReadinessResolverV2
	var runtimeResolver versionedMTLSRuntimeResolver
	if versioned {
		vwriter, vreader, err := openVersionedMTLSListenerPools(startup, dsn, authDSN, writer, reader)
		if err != nil {
			log.Fatal(errMTLSInboundConfig)
		}
		defer vwriter.Close()
		defer vreader.Close()
		writer.Close()
		reader.Close()
		// Dedicated versioned roles never grant the old API key/lookup path.
		intake := versionedMTLSOutboundStore{eventPlanOutboundStore{postgresStore{vwriter}}}
		writes = intake
		admission = versionedMTLSAdmission(intake)
		lookup = versionedMTLSListenerStore{db: vreader}.lookup
		readinessResolverV2 = versionedMTLSReadinessStore{reader:vreader,writer:vwriter}.resolve
		runtimeResolver = versionedMTLSReadinessStore{reader:vreader,writer:vwriter}.runtime
		// Versioned readiness has its own signed current authority, never a fabricated legacy allocation.
	} else {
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
		writes = postgresStore{writer}
		lookup = store.boundMTLSLookup
		readinessResolver = store.resolveMTLSReadiness
		admission = newRuntimeAdmission(postgresStore{writer}, true)
		admission.fair = &fairWriter{capacity: 12, maxWaiting: 32}
		admission.enableBoundedLocalWait()
		admission.rateRetryAfter = "1"
		admission.rate = func(ctx context.Context, project string) (bool, error) {
			return (postgresStore{writer}).takeProjectToken(ctx, project, 100*time.Millisecond, 60)
		}
	}
	instancePublic, instanceSigner, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		log.Fatal(errMTLSInboundConfig)
	}
	instance := hex.EncodeToString(instancePublic)
	apiHandler := api{
		publicV2API: true,
		writes:      writes,
		admission:   admission,
	}.routes()
	// Only a genuinely TLS-authenticated and bound token reaches this header.
	// The external probe uses it to attest this exact living listener, never
	// an ordinary API response or stale process.
	witness := mtlsEdgeWitness(instance, apiHandler)
	srv := &http.Server{
		Addr: listen, TLSConfig: tlsConfig, Handler: inboundMTLSGateAtPort(
			host, publicPort, lookup, witness,
		),
		ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 8 * time.Second,
		WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16 * 1024,
		// TLS/proxy/configuration errors may contain certificate identities or
		// caller-controlled text. Keep connection diagnostics private.
		ErrorLog: log.New(io.Discard, "", 0),
	}
	// This separate private read-only listener has no public router. Missing
	// infrastructure verifier/grant disables readiness proof, not actual
	// certificate-bound admission. It shares the exact restricted auth role.
	var readiness *http.Server
	if readinessResolver != nil || readinessResolverV2 != nil {
	if public, err := readMTLSFile("/run/mtls-issuer/control-verifier", 128, false); err == nil {
		key, err := base64.RawURLEncoding.Strict().DecodeString(string(bytes.TrimSpace(public)))
		if err == nil && len(key) == ed25519.PublicKeySize {
			address, addressErr := privateMTLSReadinessAddress(startup)
			if addressErr == nil {
				listener, listenErr := net.Listen("tcp", address)
				if listenErr != nil {
					log.Print("private mTLS readiness listener unavailable")
				} else {
					handler := mtlsReadinessHandler(instance, ed25519.PublicKey(key), instanceSigner, readinessResolver)
					if readinessResolverV2 != nil {
						handler = versionedMTLSReadinessHandler(instance, ed25519.PublicKey(key), instanceSigner, readinessResolverV2)
						if runtimeResolver != nil {
							mux:=http.NewServeMux()
							mux.Handle(versionedMTLSRuntimePath,versionedMTLSRuntimeReadinessHandler(instance,ed25519.PublicKey(key),instanceSigner,runtimeResolver))
							mux.Handle("/",handler)
							handler=mux
						}
					}
					readiness = &http.Server{
						Handler:           handler,
						ReadHeaderTimeout: 2 * time.Second, ReadTimeout: 3 * time.Second,
						WriteTimeout: 3 * time.Second, IdleTimeout: 5 * time.Second,
						MaxHeaderBytes: 4096, ErrorLog: log.New(io.Discard, "", 0),
					}
					go func() {
						if err := readiness.Serve(listener); err != nil && !errors.Is(err, http.ErrServerClosed) {
							log.Print("private mTLS readiness listener stopped")
						}
					}()
				}
			}
		}
	}
	}
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		if readiness != nil {
			_ = readiness.Shutdown(shutdown)
		}
		_ = srv.Shutdown(shutdown)
	}()
	log.Print("isolated mutual TLS ingestion starting")
	if err = srv.ListenAndServeTLS("", ""); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal("isolated mutual TLS ingestion listener failed")
	}
	<-stopped
}
