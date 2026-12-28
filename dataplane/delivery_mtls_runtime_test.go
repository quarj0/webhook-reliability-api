package main

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"sync/atomic"
	"testing"
	"time"
)

func TestRequiredMTLSWorkerRealDeliveryAndRevokeBeforeBody(t *testing.T) {
	t.Run("legacy_hmac", func(t *testing.T) {
		testRequiredMTLSWorkerRealDeliveryAndRevokeBeforeBody(t, false)
	})
	t.Run("standard_webhooks", func(t *testing.T) {
		testRequiredMTLSWorkerRealDeliveryAndRevokeBeforeBody(t, true)
	})
}

func testRequiredMTLSWorkerRealDeliveryAndRevokeBeforeBody(t *testing.T, standard bool) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	var workspace, generation string
	if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text,gen_random_uuid()::text").Scan(&workspace, &generation); err != nil {
		t.Fatal(err)
	}
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", tenant.project, workspace)
	exec("INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at) VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,100,clock_timestamp()+interval '10 minutes')", workspace)
	exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=$1::uuid", tenant.project)
	exec("INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,inbound_enabled,outbound_enabled,expires_at) VALUES($1::uuid,$2::uuid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,true,true,now()+interval '30 minutes')", tenant.project, workspace)
	now := time.Now()
	ca := newMTLSTestAuthority(t, now)
	cert, keyPEM := ca.issue(t, 2, mtlsClientTemplate(now))
	pair, err := parseDeliveryClientCertificate(cert, keyPEM, now)
	if err != nil {
		t.Fatal(err)
	}
	fp := sha256.Sum256(pair.Leaf.Raw)
	receiverURL := "https://receiver.example/receive"
	urlHash := sha256.Sum256([]byte(receiverURL))
	serverCert, serverKey := ca.issue(t, 3, &x509.Certificate{Subject: pkix.Name{CommonName: "receiver.example"}, DNSNames: []string{"receiver.example"}, NotBefore: now.Add(-time.Minute), NotAfter: now.Add(time.Hour), ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}})
	serverPair, err := tls.X509KeyPair(serverCert, serverKey)
	if err != nil {
		t.Fatal(err)
	}
	trust := x509.NewCertPool()
	trust.AddCert(ca.certificate)
	var requests, connects, legacyCalls atomic.Int64
	secret := "isolated-mtls-signing-fixture"
	standardKey := bytes.Repeat([]byte{9}, 32)
	if standard {
		secret = "whsec_" + base64.StdEncoding.EncodeToString(standardKey)
	}
	receiver := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		body, err := io.ReadAll(r.Body)
		if err != nil || len(r.TLS.VerifiedChains) == 0 || sha256.Sum256(r.TLS.PeerCertificates[0].Raw) != fp {
			w.WriteHeader(401)
			return
		}
		if standard {
			id := r.Header.Get("Webhook-Id")
			stamp := r.Header.Get("Webhook-Timestamp")
			mac := hmac.New(sha256.New, standardKey)
			mac.Write([]byte(id + "." + stamp + "."))
			mac.Write(body)
			if id == "" || id != r.Header.Get("X-Webhook-Id") || stamp == "" ||
				r.Header.Get("X-Webhook-Signature") != "" ||
				!hmac.Equal([]byte(r.Header.Get("Webhook-Signature")), []byte("v1,"+base64.StdEncoding.EncodeToString(mac.Sum(nil)))) {
				w.WriteHeader(401)
				return
			}
		} else {
			mac := hmac.New(sha256.New, []byte(secret))
			mac.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
			mac.Write(body)
			if !hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
				w.WriteHeader(401)
				return
			}
		}
		w.WriteHeader(204)
	}))
	receiver.TLS = &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{serverPair}, ClientAuth: tls.RequireAndVerifyClientCert, ClientCAs: trust}
	receiver.StartTLS()
	defer receiver.Close()
	proxyServer := mtlsFixtureProxy(t, receiver.Listener.Addr().String(), &connects)
	defer proxyServer.Close()
	proxy, _ := url.Parse(proxyServer.URL)
	scope := destinationScope{project: tenant.project, destination: tenant.endpoints[0]}
	key := bytes.Repeat([]byte{5}, 32)
	block, _ := aes.NewCipher(key)
	gcm, _ := cipher.NewGCM(block)
	seal := func(version string, value any) []byte {
		t.Helper()
		raw, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		nonce := make([]byte, gcm.NonceSize())
		if _, err := rand.Read(nonce); err != nil {
			t.Fatal(err)
		}
		return gcm.Seal(nonce, nonce, raw, []byte("hookstride:go-destination:"+version+":"+scope.project+":"+scope.destination))
	}
	innerConfig := map[string]any{"url": receiverURL, "secret": secret}
	version := "v1"
	if standard {
		version = "v3"
		innerConfig["signing_protocol"] = "standard_webhooks"
	}
	inner := seal(version, innerConfig)
	material := sealedMTLSMaterial{Workspace: workspace, Project: scope.project, Destination: scope.destination, Environment: "production", Generation: generation,
		ReceiverURLDigest: hex.EncodeToString(urlHash[:]), CertificateFingerprint: hex.EncodeToString(fp[:]), IssuedAt: now.Unix(), ExpiresAt: now.Unix() + 120,
		Delivery: inner, CertificatePEM: string(cert), PrivateKeyPEM: string(keyPEM)}
	blob := seal("v4", material)
	publish := "SELECT hookstride_data.publish_mtls_delivery_projection($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5,$6,$7)"
	tombstone := "SELECT hookstride_data.tombstone_required_mtls_delivery($1::uuid,$2::uuid,$3::uuid,$4::uuid)"
	var accepted bool
	if err := pool.QueryRow(ctx, publish, scope.project, workspace, scope.destination, generation, blob, time.Unix(material.ExpiresAt, 0), nil).Scan(&accepted); err != nil || !accepted {
		t.Fatalf("publish: %v %v", accepted, err)
	}
	store := postgresStore{pool}
	eventKey := sha256.Sum256([]byte(tenant.key))
	makeJob := func() deliveryJob {
		t.Helper()
		events, _, err := store.accept(ctx, eventKey, acceptance{Deliveries: []delivery{{scope.destination, "mtls.acceptance", json.RawMessage("{\"ok\":true}")}}})
		if err != nil || len(events) != 1 {
			t.Fatalf("intake: %v", err)
		}
		job, err := store.claimDelivery(ctx, destinationScope{project: scope.project}, deliveryLease)
		if err != nil || job == nil || job.id != events[0].ID || !job.mtlsRequired {
			t.Fatalf("claim: %v", err)
		}
		return *job
	}
	resolver, err := newProjectDeliveryResolver(scope.project, key)
	if err != nil {
		t.Fatal(err)
	}
	var revokeOnHandshake atomic.Bool
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{project: scope.project}},
		resolveTarget: resolver, mtlsProxy: proxy, client: &http.Client{Transport: mtlsForbiddenRoundTripper{calls: &legacyCalls}},
		mtlsClientFactory: func(s destinationScope, u string, p *url.URL, cert, key []byte, n time.Time, verify func(context.Context) error) (*destinationMTLSClient, error) {
			checked := func(check context.Context) error {
				if revokeOnHandshake.CompareAndSwap(true, false) {
					var ok bool
					if err := pool.QueryRow(check, tombstone, scope.project, workspace, scope.destination, generation).Scan(&ok); err != nil || !ok {
						return errMTLSScope
					}
				}
				return verify(check)
			}
			c, err := newDestinationMTLSClient(s, u, p, cert, key, n, checked)
			if err == nil {
				c.client.Transport.(*http.Transport).TLSClientConfig.RootCAs = trust
			}
			return c, err
		},
	}
	job := makeJob()
	delivered, err := worker.dispatch(ctx, job, time.Now())
	if err != nil || delivered.outcome != "delivered" || requests.Load() != 1 || connects.Load() != 1 || legacyCalls.Load() != 0 {
		t.Fatalf("mTLS actual delivery failed: %v %v requests=%d connects=%d", err, delivered.outcome, requests.Load(), connects.Load())
	}
	if wrote, err := store.finishDelivery(ctx, job, delivered); err != nil || !wrote {
		t.Fatalf("finish: %v %v", wrote, err)
	}
	job = makeJob()
	revokeOnHandshake.Store(true)
	denied, err := worker.dispatch(ctx, job, time.Now())
	if err != nil || denied.outcome == "delivered" || requests.Load() != 1 || connects.Load() != 2 || legacyCalls.Load() != 0 {
		t.Fatalf("revoke-after-TLS allowed body or legacy: %v %v requests=%d connects=%d legacy=%d", err, denied.outcome, requests.Load(), connects.Load(), legacyCalls.Load())
	}
}

type mtlsForbiddenRoundTripper struct{ calls *atomic.Int64 }

func (t mtlsForbiddenRoundTripper) RoundTrip(*http.Request) (*http.Response, error) {
	t.calls.Add(1)
	return nil, errMTLSScope
}
