package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestInboundMTLSBoundTransactionRechecksGrant(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	other := seedTenant(t, ctx, pool, 100)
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
	mustExec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
 VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,100,clock_timestamp()+interval '1 hour')`, workspace)
	mustExec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", tenant.project, workspace)
	mustExec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '1 hour' WHERE id=$1::uuid", tenant.project)
	mustExec("INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,listener_login,ingress_writer_login,inbound_enabled,outbound_enabled,expires_at) VALUES($1::uuid,$2::uuid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,true,false,now()+interval '30 minutes')", tenant.project, workspace)
	var internal [32]byte
	if _, err := rand.Read(internal[:]); err != nil {
		t.Fatal(err)
	}
	external := sha256.Sum256([]byte(inboundFixtureKey + tenant.project))
	cert := sha256.Sum256([]byte("test cert " + tenant.project))
	mustExec("INSERT INTO hookstride_data.api_keys(digest,project_id,expires_at,scopes) VALUES($1,$2::uuid,now()+interval '5 minutes',ARRAY['events:write'])", internal[:], tenant.project)
	mustExec(`INSERT INTO hookstride_data.inbound_mtls_keys(external_digest,internal_digest,certificate_fingerprint,workspace_id,project_id,environment,generation,expires_at)
 VALUES($1,$2,$3,$4::uuid,$5::uuid,'production',gen_random_uuid(),now()+interval '2 minutes')`, external[:], internal[:], cert[:], workspace, tenant.project)
	store := postgresStore{pool}
	identity, err := store.boundMTLSLookup(ctx, cert, external)
	if err != nil || identity.project != tenant.project || identity.workspace != workspace || identity.internal != internal {
		t.Fatalf("binding: %v", err)
	}
	admissionCtx := context.WithValue(ctx, boundMTLSContextKey{}, identity)
	input := acceptance{Scope: "fanout", WithDetail: true, Deliveries: []delivery{{tenant.endpoints[0], "mtls.fixture", json.RawMessage(`{}`)}}}
	if ev, _, err := store.accept(admissionCtx, internal, input); err != nil || len(ev) != 1 {
		t.Fatalf("authorized intake: %v", err)
	}
	input.Deliveries[0].Endpoint = other.endpoints[0]
	if _, _, err := store.accept(admissionCtx, internal, input); !errors.Is(err, errDestination) {
		t.Fatalf("cross-project destination: %v", err)
	}
	input.Deliveries[0].Endpoint = tenant.endpoints[0]
	denied := func(id boundMTLSIdentity) {
		t.Helper()
		requestCtx := context.WithValue(ctx, boundMTLSContextKey{}, id)
		if _, _, err := store.accept(requestCtx, internal, input); !errors.Is(err, errAuthorization) {
			t.Fatalf("grant must be rechecked: %v", err)
		}
	}
	assertDeniedLookup := func(certDigest, keyDigest [32]byte) {
		t.Helper()
		if _, err := store.boundMTLSLookup(ctx, certDigest, keyDigest); !errors.Is(err, errAuthorization) {
			t.Fatalf("production gate accepted invalid binding: %v", err)
		}
	}
	assertDeniedLookup(sha256.Sum256([]byte("wrong certificate")), external)
	assertDeniedLookup(cert, sha256.Sum256([]byte("wrong token")))
	// A live token and cert cannot authorize a project in another workspace.
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET project_id=$2::uuid WHERE external_digest=$1", external[:], other.project)
	assertDeniedLookup(cert, external)
	denied(identity)
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET project_id=$2::uuid WHERE external_digest=$1", external[:], tenant.project)
	// Rehearse unauthorized scope with an independently issued read-only
	// key in a disposable transaction, preserving the immutable grants.
	scopeTx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer scopeTx.Rollback(ctx)
	readOnly := sha256.Sum256([]byte("mtls read-only fixture " + tenant.project))
	if _, err := scopeTx.Exec(ctx, "INSERT INTO hookstride_data.api_keys(digest,project_id,expires_at,scopes) VALUES($1,$2::uuid,now()+interval '5 minutes',ARRAY['events:read'])", readOnly[:], tenant.project); err != nil {
		t.Fatal(err)
	}
	if _, err := scopeTx.Exec(ctx, "UPDATE hookstride_data.inbound_mtls_keys SET internal_digest=$2 WHERE external_digest=$1", external[:], readOnly[:]); err != nil {
		t.Fatal(err)
	}
	readOnlyIdentity := identity
	readOnlyIdentity.internal = readOnly
	if _, err := lookupBoundMTLSKey(ctx, scopeTx, external, cert, nil); !errors.Is(err, errAuthorization) {
		t.Fatalf("read-only scope admitted by initial binding lookup: %v", err)
	}
	if _, err := lookupBoundMTLSKey(ctx, scopeTx, external, cert, &readOnlyIdentity); !errors.Is(err, errAuthorization) {
		t.Fatalf("read-only scope admitted: %v", err)
	}
	if err := scopeTx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	// An independently revoked operator scope wins even while the token and
	// certificate are both still live and the original lookup already passed.
	mustExec("UPDATE hookstride_data.mtls_runtime_authority SET inbound_enabled=false WHERE project_id=$1::uuid", tenant.project)
	assertDeniedLookup(cert, external)
	denied(identity)
	mustExec("UPDATE hookstride_data.mtls_runtime_authority SET inbound_enabled=true WHERE project_id=$1::uuid", tenant.project)
	// Live certificate binding but revoked or expired backing key.
	mustExec("UPDATE hookstride_data.api_keys SET revoked_at=now() WHERE digest=$1", internal[:])
	assertDeniedLookup(cert, external)
	denied(identity)
	mustExec("UPDATE hookstride_data.api_keys SET revoked_at=NULL,expires_at=now()-interval '1 second' WHERE digest=$1", internal[:])
	assertDeniedLookup(cert, external)
	denied(identity)
	mustExec("UPDATE hookstride_data.api_keys SET expires_at=now()+interval '5 minutes' WHERE digest=$1", internal[:])
	wrong := identity
	wrong.workspace = other.project
	denied(wrong)
	wrong = identity
	wrong.project = other.project
	denied(wrong)
	wrong = identity
	wrong.environment = "testing"
	denied(wrong)
	wrong = identity
	wrong.certificate = sha256.Sum256([]byte("different cert"))
	denied(wrong)
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET generation=gen_random_uuid() WHERE external_digest=$1", external[:])
	denied(identity)
	identity, err = lookupBoundMTLSKey(ctx, pool, external, cert, nil)
	if err != nil {
		t.Fatal(err)
	}
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET revoked_at=now() WHERE external_digest=$1", external[:])
	denied(identity)
	if _, err := lookupBoundMTLSKey(ctx, pool, external, cert, nil); !errors.Is(err, errAuthorization) {
		t.Fatalf("revoked key lookup: %v", err)
	}
	mustExec("UPDATE hookstride_data.inbound_mtls_keys SET revoked_at=NULL,expires_at=now()-interval '1 second' WHERE external_digest=$1", external[:])
	denied(identity)
	// Neither an mTLS audience token nor hex-encoded synthetic digest works
	// through legacy ordinary key parsing/acceptance.
	for _, token := range []string{inboundFixtureKey, "whrk_" + hex.EncodeToString(internal[:])} {
		req := httptest.NewRequest(http.MethodPost, "http://legacy.example/api/v2/events/", nil)
		req.Header.Set("Authorization", "Bearer "+token)
		digest, ok := keyDigest(req)
		if ok {
			if _, _, err := store.accept(ctx, digest, input); !errors.Is(err, errAuthorization) {
				t.Fatalf("ordinary key accepted synthetic material: %v", err)
			}
		}
	}
	var events, outbox, used int
	if err := pool.QueryRow(ctx, `
    SELECT (SELECT count(*) FROM hookstride_data.events WHERE project_id IN($1::uuid,$2::uuid)),
           (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project IN($1::uuid,$2::uuid)),
           (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$3::uuid)
    `, tenant.project, other.project, workspace).Scan(&events, &outbox, &used); err != nil || events != 1 || outbox != 1 || used != 1 {
		t.Fatalf("negative attempts mutated state: %d/%d/%d %v", events, outbox, used, err)
	}
	normal := sha256.Sum256([]byte(tenant.key))
	input.Deliveries[0].Endpoint = tenant.endpoints[0]
	if ev, _, err := store.accept(ctx, normal, input); err != nil || len(ev) != 1 {
		t.Fatalf("ordinary existing key changed: %v", err)
	}
}
