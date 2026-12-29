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
	clientPair := managedFixtureLeaf(t, ca, signer, workspace, tenant.project)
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
	send := func(client *http.Client, path, rawToken, endpoint, idem string, status int, allowHold ...bool) ([]byte, string) {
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
		if len(allowHold) > 0 && allowHold[0] {
			req.Header.Set("X-Hookstride-Accept-Held-Events", "1")
		}
		resp, err := client.Do(req)
		if status == 0 {
			if err == nil {
				resp.Body.Close()
				t.Fatal("missing client certificate accepted")
			}
			return nil, ""
		}
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		b, readErr := io.ReadAll(io.LimitReader(resp.Body, 1024))
		if readErr != nil {
			t.Fatal(readErr)
		}
		if resp.StatusCode != status {
			t.Fatalf("got %d want %d: %s", resp.StatusCode, status, b)
		}
		return b, resp.Header.Get("Retry-After")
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
	// Commission a synthetic exhausted grant for the same scope after the
	// ordinary funded path. Test the real bound TLS listener, not just a
	// pre-populated trusted context, while its writer's lane is occupied.
	mustExec("UPDATE hookstride_data.workspace_intake_grants SET allocated=1,allocation_id=gen_random_uuid(),allocation_epoch=1 WHERE workspace_id=$1", workspace)
	mustExec("INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) SELECT allocation_id,$2 FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1", workspace, tenant.project)
	mustExec("UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=1,worker_until=clock_timestamp()+interval '2 minutes' WHERE singleton")
	t.Cleanup(func() {
		mustExec("UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=0,worker_until=NULL WHERE singleton")
		// Advance the disposable fixture past its deadline and use the
		// real expiry transition; the guard correctly forbids raw deletion
		// of active acknowledged holds.
		mustExec("UPDATE hookstride_data.credit_holds SET created_at=clock_timestamp()-interval '2 hours',expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1 AND state='held'", tenant.project)
		mustExec("SELECT hookstride_data.expire_credit_hold(id) FROM hookstride_data.credit_holds WHERE project_id=$1 AND state='held'", tenant.project)
		mustExec("DELETE FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key='mtls-busy'", tenant.project)
		mustExec("DELETE FROM hookstride_data.events WHERE project_id=$1 AND status='expired_for_credits'", tenant.project)
		mustExec("DELETE FROM hookstride_data.credit_holds WHERE project_id=$1 AND state='expired'", tenant.project)
		mustExec("DELETE FROM hookstride_data.credit_hold_expiry_notices WHERE workspace_id=$1", workspace)
	})
	var permits []func()
	releaseLane := func() {
		for _, release := range permits {
			release()
		}
		permits = nil
	}
	t.Cleanup(releaseLane)
	for {
		release := store.tryCreditHoldLane()
		if release == nil {
			break
		}
		permits = append(permits, release)
	}
	if len(permits) == 0 {
		t.Fatal("test writer has no hold slots")
	}
	prior, priorDelay := send(valid, path, token, tenant.endpoints[0], "mtls-busy", 429)
	if priorDelay != "60" || !strings.Contains(string(prior), "EVENT_QUOTA_EXCEEDED") {
		t.Fatalf("old mTLS client lost its quota response: %s", prior)
	}
	busy, retry := send(valid, path, token, tenant.endpoints[0], "mtls-busy", 429, true)
	if retry != "1" || !strings.Contains(string(busy), "CREDIT_HOLD_BUSY") {
		t.Fatalf("busy mTLS submission acknowledged ambiguously: %s", busy)
	}
	var stored bool
	if err := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key='mtls-busy')", tenant.project).Scan(&stored); err != nil || stored {
		t.Fatalf("busy mTLS submission left durable receipt: %t %v", stored, err)
	}
	releaseLane()
	accepted, _ := send(valid, path, token, tenant.endpoints[0], "mtls-busy", 202, true)
	repeated, _ := send(valid, path, token, tenant.endpoints[0], "mtls-busy", 200, true)
	var first, dup event
	if json.Unmarshal(accepted, &first) != nil || json.Unmarshal(repeated, &dup) != nil || !uuidPattern.MatchString(first.ID) ||
		first.ID != dup.ID || first.Status != heldCreditStatus || dup.Status != heldCreditStatus ||
		first.CreditHoldExpiresAt == nil || dup.CreditHoldExpiresAt == nil || !first.CreditHoldExpiresAt.Equal(*dup.CreditHoldExpiresAt) {
		t.Fatal("bound TLS retry changed accepted hold receipt")
	}

	// Same TLS client with existing reusable connection must revalidate each request.
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET revoked_at=now() WHERE external_digest=$1", external[:])
	send(valid, path, token, tenant.endpoints[0], "revoked", 401)
	var events, outbox, used int
	if err := pool.QueryRow(ctx, `SELECT
        (SELECT count(*) FROM hookstride_data.events WHERE project_id IN($1::uuid,$2::uuid)),
        (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project IN($1::uuid,$2::uuid)),
        (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$3::uuid)`, tenant.project, foreign.project, workspace).Scan(&events, &outbox, &used); err != nil || events != 2 || outbox != 1 || used != 1 {
		t.Fatalf("denies or duplicate mutated durable accounting: %d/%d/%d %v", events, outbox, used, err)
	}
}
