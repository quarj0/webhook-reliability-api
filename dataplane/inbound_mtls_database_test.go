package main

import (
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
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
	// Use a separate actual authentication login with EXECUTE only. This
	// grants no access to the ordinary API key or customer project tables.
	role := "mtls_auth_" + strings.ReplaceAll(tenant.project, "-", "")[:16]
	quoted := pgx.Identifier{role}.Sanitize()
	mustExec("CREATE ROLE " + quoted + " LOGIN PASSWORD 'mtls-fixture-local-only' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
	mustExec("GRANT USAGE ON SCHEMA hookstride_data TO " + quoted)
	mustExec("GRANT EXECUTE ON FUNCTION hookstride_data.lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid) TO " + quoted)
	conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	conf.ConnConfig.User = role
	conf.ConnConfig.Password = "mtls-fixture-local-only"
	reader, err := pgxpool.NewWithConfig(ctx, conf)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		reader.Close()
		mustExec("DELETE FROM hookstride_data.mtls_runtime_authority WHERE project_id=$1::uuid", tenant.project)
		mustExec("DROP OWNED BY " + quoted)
		mustExec("DROP ROLE " + quoted)
	})
	var denied *pgconn.PgError
	if _, err = reader.Exec(ctx, "SELECT digest FROM hookstride_data.api_keys"); !errors.As(err, &denied) || denied.Code != "42501" {
		t.Fatalf("auth reader direct table access: %v", err)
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
	mustExec("INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,listener_login,ingress_writer_login,inbound_enabled,outbound_enabled,expires_at) VALUES($1::uuid,$2::uuid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,to_regrole($3)::oid,to_regrole(session_user)::oid,true,false,now()+interval '30 minutes')", tenant.project, workspace, role)
	mustExec("INSERT INTO hookstride_data.api_keys(digest,project_id,expires_at,scopes) VALUES($1,$2::uuid,now()+interval '5 minutes',ARRAY['events:write'])", internal[:], tenant.project)
	mustExec(`INSERT INTO hookstride_data.inbound_mtls_keys(external_digest,internal_digest,certificate_fingerprint,workspace_id,project_id,environment,generation,expires_at)
        VALUES($1,$2,$3,$4::uuid,$5::uuid,'production',gen_random_uuid(),now()+interval '2 minutes')`, external[:], internal[:], cert[:], workspace, tenant.project)
	store := postgresStore{pool}
	svc := (api{publicV2API: true, writes: store, admission: newRuntimeAdmission(store, true)}).routes()
	if _, err := store.boundMTLSLookup(ctx, cert, external); !errors.Is(err, errAuthorization) {
		t.Fatalf("unassigned writer could authenticate: %v", err)
	}
	authStore := postgresStore{reader}
	server := httptest.NewUnstartedServer(inboundMTLSGate(inboundFixtureHost, authStore.boundMTLSLookup, svc))
	server.TLS = cfg
	server.StartTLS()
	t.Cleanup(server.Close)
	newClient := func(pairs ...tls.Certificate) *http.Client {
		tr := &http.Transport{TLSClientConfig: &tls.Config{RootCAs: trust, ServerName: inboundFixtureHost, Certificates: pairs, MinVersion: tls.VersionTLS12}}
		t.Cleanup(tr.CloseIdleConnections)
		return &http.Client{Transport: tr, Timeout: 3 * time.Second}
	}
	sendPayload := func(client *http.Client, path, rawToken, endpoint, idem, payload string, status int) []byte {
		t.Helper()
		body := fmt.Sprintf("{\"endpoint\":%q,\"event_type\":\"mtls.fixture\",\"payload\":%s}", endpoint, payload)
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
			return nil
		}
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		b, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
		if resp.StatusCode != status {
			t.Fatalf("got %d want %d: %s", resp.StatusCode, status, b)
		}
		return b
	}
	send := func(client *http.Client, path, rawToken, endpoint, idem string, status int) {
		sendPayload(client, path, rawToken, endpoint, idem, "{}", status)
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
	// Simulate a formerly accepted over-budget payload under the bound
	// internal write scope. The exact historical receipt is available only
	// to the live authenticated certificate and cannot disclose a payload.
	over := numericExpansionFixture(9)
	items, normalizeErr := normalizeDeliveries([]delivery{{tenant.endpoints[0], "mtls.fixture", json.RawMessage(over)}})
	if !errors.Is(normalizeErr, errStoredPayloadBudget) {
		t.Fatal(normalizeErr)
	}
	canonical, err := json.Marshal(items)
	if err != nil {
		t.Fatal(err)
	}
	history, _, err := store.accept(ctx, internal, acceptance{
		Scope: tenant.endpoints[0], Key: "old-budget", Deliveries: items, WithDetail: true, Fingerprint: sha256.Sum256(canonical),
	})
	if err != nil || len(history) != 1 {
		t.Fatalf("historical fixture: %v", err)
	}
	sendPayload(newClient(otherPair), path, token, tenant.endpoints[0], "old-budget", over, 401)
	prior := sendPayload(valid, path, token, tenant.endpoints[0], "old-budget", over, 200)
	if !strings.Contains(string(prior), history[0].ID) || strings.Contains(string(prior), `"payload"`) {
		t.Fatalf("bound receipt missing or disclosed payload: %s", prior)
	}
	sendPayload(valid, path, token, tenant.endpoints[0], "new-budget", over, 400)
	// Same TLS client with existing reusable connection must revalidate each request.
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET revoked_at=now() WHERE external_digest=$1", external[:])
	send(valid, path, token, tenant.endpoints[0], "revoked", 401)
	sendPayload(valid, path, token, tenant.endpoints[0], "old-budget", over, 401)
	var events, outbox, used int
	if err := pool.QueryRow(ctx, `SELECT
        (SELECT count(*) FROM hookstride_data.events WHERE project_id IN($1::uuid,$2::uuid)),
        (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project IN($1::uuid,$2::uuid)),
        (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$3::uuid)`, tenant.project, foreign.project, workspace).Scan(&events, &outbox, &used); err != nil || events != 2 || outbox != 2 || used != 2 {
		t.Fatalf("denies or duplicate mutated durable accounting: %d/%d/%d %v", events, outbox, used, err)
	}
}
