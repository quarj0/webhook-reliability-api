package main

import (
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// Real TLS and the production database authorizer + durable event-write API,
// not a fixture callback. It also runs in the no-skip PostgreSQL hosted gate.
func TestInboundMTLSRealTLSDatabaseBoundary(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	foreign := seedTenant(t, ctx, pool, 100)
	var workspace string
	if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text").Scan(&workspace); err != nil {
		t.Fatal(err)
	}
	mustExec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	ca, signer := inboundTestCA(t)
	serverPair := inboundTestLeaf(t, ca, signer, true, 2)
	clientPair := inboundTestLeaf(t, ca, signer, false, 3)
	otherPair := inboundTestLeaf(t, ca, signer, false, 4)
	trust := x509.NewCertPool()
	trust.AddCert(ca)
	cfg, err := inboundMTLSTLSConfig(inboundFixtureHost, serverPair, trust)
	if err != nil {
		t.Fatal(err)
	}
	var externalRaw, internal [32]byte
	if _, err := rand.Read(externalRaw[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := rand.Read(internal[:]); err != nil {
		t.Fatal(err)
	}
	token := "whmtls_" + hex.EncodeToString(externalRaw[:])
	external := sha256.Sum256([]byte(token))
	cert := sha256.Sum256(clientPair.Certificate[0])
	mustExec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
        VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,100,clock_timestamp()+interval '1 hour')`, workspace)
	mustExec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", tenant.project, workspace)
	mustExec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '1 hour' WHERE id=$1::uuid", tenant.project)
	mustExec("INSERT INTO hookstride_data.api_keys(digest,project_id,expires_at) VALUES($1,$2::uuid,now()+interval '5 minutes')", internal[:], tenant.project)
	mustExec(`INSERT INTO hookstride_data.inbound_mtls_keys(external_digest,internal_digest,certificate_fingerprint,workspace_id,project_id,environment,generation,expires_at)
        VALUES($1,$2,$3,$4::uuid,$5::uuid,'production',gen_random_uuid(),now()+interval '2 minutes')`, external[:], internal[:], cert[:], workspace, tenant.project)
	store := postgresStore{pool}
	svc := (api{publicV2API: true, writes: store, admission: newRuntimeAdmission(store, true)}).routes()
	server := httptest.NewUnstartedServer(inboundMTLSGate(inboundFixtureHost, store.boundMTLSLookup, svc))
	server.TLS = cfg
	server.StartTLS()
	t.Cleanup(server.Close)
	newClient := func(pairs ...tls.Certificate) *http.Client {
		tr := &http.Transport{TLSClientConfig: &tls.Config{RootCAs: trust, ServerName: inboundFixtureHost, Certificates: pairs, MinVersion: tls.VersionTLS12}}
		t.Cleanup(tr.CloseIdleConnections)
		return &http.Client{Transport: tr, Timeout: 3 * time.Second}
	}
	send := func(client *http.Client, path, rawToken, endpoint, idem string, status int) {
		t.Helper()
		body := fmt.Sprintf("{\"endpoint\":%q,\"event_type\":\"mtls.fixture\",\"payload\":{}}", endpoint)
		req, err := http.NewRequest(http.MethodPost, server.URL+path, strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		req.Host = inboundFixtureHost
		req.Header.Set("Authorization", "Bearer "+rawToken)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", idem)
		resp, err := client.Do(req)
		if status == 0 {
			if err == nil {
				resp.Body.Close()
				t.Fatal("missing client certificate accepted")
			}
			return
		}
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		if resp.StatusCode != status {
			b, _ := io.ReadAll(io.LimitReader(resp.Body, 1024))
			t.Fatalf("got %d want %d: %s", resp.StatusCode, status, b)
		}
	}
	valid := newClient(clientPair)
	const path = "/api/v2/events/"
	send(newClient(), path, token, tenant.endpoints[0], "missing-cert", 0)
	send(newClient(otherPair), path, token, tenant.endpoints[0], "wrong-cert", 401)
	send(valid, path, inboundFixtureKey, tenant.endpoints[0], "wrong-token", 401)
	send(valid, path, token, foreign.endpoints[0], "foreign", 400)
	send(valid, "/api/v2/events/export/", token, tenant.endpoints[0], "read", 404)
	send(valid, path, token, tenant.endpoints[0], "allowed", 201)
	send(valid, path, token, tenant.endpoints[0], "allowed", 200)
	// Same TLS client with existing reusable connection must revalidate each request.
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET revoked_at=now() WHERE external_digest=$1", external[:])
	send(valid, path, token, tenant.endpoints[0], "revoked", 401)
	var events, outbox, used int
	if err := pool.QueryRow(ctx, `SELECT
        (SELECT count(*) FROM hookstride_data.events WHERE project_id IN($1::uuid,$2::uuid)),
        (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project IN($1::uuid,$2::uuid)),
        (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$3::uuid)`, tenant.project, foreign.project, workspace).Scan(&events, &outbox, &used); err != nil || events != 1 || outbox != 1 || used != 1 {
		t.Fatalf("denies or duplicate mutated durable accounting: %d/%d/%d %v", events, outbox, used, err)
	}
}
