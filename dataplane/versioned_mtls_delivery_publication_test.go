package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestActualVersionedMTLSDelivery(t *testing.T) {
	dsn, ownerDSN := os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_WORKER_DSN"), os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_OWNER_DSN")
	if dsn == "" || ownerDSN == "" {
		t.Skip("requires disposable paid Custom mTLS authority")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 35*time.Second)
	defer cancel()
	cfg, err := pgxpool.ParseConfig(dsn)
	ownerCfg, ownerErr := pgxpool.ParseConfig(ownerDSN)
	if err != nil || ownerErr != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.Database != "test_hookstride_source_test" ||
		cfg.ConnConfig.User != "versioned_mtls_worker_fixture" ||
		ownerCfg.ConnConfig.Host != cfg.ConnConfig.Host || ownerCfg.ConnConfig.Port != cfg.ConnConfig.Port ||
		ownerCfg.ConnConfig.Database != cfg.ConnConfig.Database ||
		os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("requires exact disposable TLS worker and owner fixture")
	}
	db := newRuntimePool(ctx, cfg, 2, "1")
	defer db.Close()
	owner, err := pgxpool.NewWithConfig(ctx, ownerCfg)
	if err != nil {
		t.Fatal(err)
	}
	defer owner.Close()
	project, destination := os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_PROJECT"), os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_DESTINATION")
	first, second := os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_FIRST"), os.Getenv("HOOKSTRIDE_VERSIONED_MTLS_SECOND")
	for _, id := range []string{project, destination, first, second} {
		if !uuidPattern.MatchString(id) {
			t.Fatal("missing exact disposable mTLS scope")
		}
	}
	scope := destinationScope{project: project, destination: destination}
	claimScope := destinationScope{project: project}
	store := postgresStore{db}
	job, err := store.claimDelivery(ctx, claimScope, deliveryLease)
	if err != nil || job == nil || job.id != first || job.destination != destination || !job.mtlsRequired {
		t.Fatalf("first actual funded mTLS lease unavailable: %v", err)
	}
	resolver, err := newProjectDeliveryResolver(project, bytes.Repeat([]byte{'d'}, 32))
	if err != nil {
		t.Fatal(err)
	}
	resolved, err := resolver(*job)
	if err != nil || resolved.mtls == nil {
		t.Fatalf("actual owner-prepared encrypted client identity unavailable: %v", err)
	}
	material := resolved.mtls
	pair, err := parseDeliveryClientCertificate([]byte(material.CertificatePEM), []byte(material.PrivateKeyPEM), time.Now())
	if err != nil {
		t.Fatal(err)
	}
	fingerprint := sha256.Sum256(pair.Leaf.Raw)
	if hex.EncodeToString(fingerprint[:]) != material.CertificateFingerprint {
		t.Fatal("actual projected leaf differs")
	}
	digest := sha256.Sum256(job.config)
	if !store.verifyMTLSDeliveryClaim(ctx, *job, scope, digest, material.CertificateFingerprint) ||
		store.verifyMTLSDeliveryClaim(ctx, *job, scope, digest, strings.Repeat("0", 64)) {
		t.Fatal("exact current source client leaf proof is not enforced")
	}
	var legacyAllowed bool
	if err := db.QueryRow(ctx,
		"SELECT hookstride_data.verify_mtls_delivery_claim($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6::uuid,$7)",
		project, job.mtlsWorkspace, destination, job.mtlsGeneration, job.id, job.lease, digest[:]).Scan(&legacyAllowed); err != nil || legacyAllowed {
		t.Fatal("legacy mTLS verifier accepted permanent versioned lineage")
	}
	now := time.Now()
	serverCA := newMTLSTestAuthority(t, now)
	serverCert, serverKey := serverCA.issue(t, 13, &x509.Certificate{
		Subject: pkix.Name{CommonName: "receiver.example"}, DNSNames: []string{"receiver.example"},
		NotBefore: now.Add(-time.Minute), NotAfter: now.Add(time.Hour),
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	})
	serverPair, err := tls.X509KeyPair(serverCert, serverKey)
	if err != nil {
		t.Fatal(err)
	}
	receiverTrust := x509.NewCertPool()
	receiverTrust.AddCert(pair.Leaf)
	serverTrust := x509.NewCertPool()
	serverTrust.AddCert(serverCA.certificate)
	var requests, connects, legacyCalls atomic.Int64
	receiver := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		body, err := io.ReadAll(io.LimitReader(r.Body, 4096))
		if err != nil || len(body) == 0 || len(r.TLS.VerifiedChains) == 0 ||
			sha256.Sum256(r.TLS.PeerCertificates[0].Raw) != fingerprint {
			w.WriteHeader(401)
			return
		}
		w.WriteHeader(204)
	}))
	receiver.TLS = &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{serverPair}, ClientAuth: tls.RequireAndVerifyClientCert, ClientCAs: receiverTrust}
	receiver.StartTLS()
	defer receiver.Close()
	proxyServer := mtlsFixtureProxy(t, receiver.Listener.Addr().String(), &connects)
	defer proxyServer.Close()
	proxy, _ := url.Parse(proxyServer.URL)
	var revokeOnHandshake atomic.Bool
	capability, err := store.customDispatchCapability(ctx)
	if err != nil || !capability {
		t.Fatal("actual combined Custom dispatch authority unavailable")
	}
	worker := deliveryWorker{
		store: store, target: deliveryTarget{scope: scope}, commissioned: true, customRate: capability,
		resolveTarget: resolver, mtlsProxy: proxy,
		client: &http.Client{Transport: mtlsForbiddenRoundTripper{calls: &legacyCalls}},
		mtlsClientFactory: func(s destinationScope, u string, p *url.URL, cert, key []byte, at time.Time, verify func(context.Context) error) (*destinationMTLSClient, error) {
			checked := func(check context.Context) error {
				if revokeOnHandshake.CompareAndSwap(true, false) {
					tag, err := owner.Exec(check, "UPDATE public.destinations_endpointmtlscredential "+
						"SET revoked_at=clock_timestamp(),credential_ciphertext='' "+
						"WHERE endpoint_id=$1::uuid AND generation=$2::uuid AND revoked_at IS NULL",
						destination, job.mtlsGeneration)
					if err != nil || tag.RowsAffected() != 1 {
						return errMTLSScope
					}
				}
				return verify(check)
			}
			client, err := newDestinationMTLSClient(s, u, p, cert, key, at, checked)
			if err == nil {
				client.client.Transport.(*http.Transport).TLSClientConfig.RootCAs = serverTrust
			}
			return client, err
		},
	}
	delivered, err := worker.dispatch(ctx, *job, time.Now())
	if err != nil || delivered.outcome != "delivered" || requests.Load() != 1 || legacyCalls.Load() != 0 {
		t.Fatalf("actual current paid mTLS failed: %v %q receivers=%d", err, delivered.outcome, requests.Load())
	}
	delivered.commissioned = true
	if wrote, err := store.finishDelivery(ctx, *job, delivered); err != nil || !wrote {
		t.Fatalf("first funded result unavailable: %v", err)
	}
	job, err = store.claimDelivery(ctx, claimScope, deliveryLease)
	if err != nil || job == nil || job.id != second || job.destination != destination || !job.mtlsRequired {
		t.Fatalf("second actual funded lease unavailable: %v", err)
	}
	revokeOnHandshake.Store(true)
	denied, err := worker.dispatch(ctx, *job, time.Now())
	if err != nil || denied.outcome == "delivered" || requests.Load() != 1 || legacyCalls.Load() != 0 ||
		revokeOnHandshake.Load() {
		t.Fatalf("source leaf revoked at handshake reached receiver or legacy HTTP: %v %q", err, denied.outcome)
	}
	denied.commissioned = true
	if wrote, err := store.finishDelivery(ctx, *job, denied); err != nil || !wrote {
		t.Fatalf("second funded result unavailable: %v", err)
	}
}
