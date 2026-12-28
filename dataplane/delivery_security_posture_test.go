package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestDashboardDeliverySecurityPostureScopeAndReceipt(t *testing.T) {
	ctx, admin := deliveryTestDatabase(t)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := admin.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	exec(retentionSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		if _, err := admin.Exec(ctx, `DROP FUNCTION hookstride_data.prune_commissioned_history(uuid);
  DROP TRIGGER recovery_notice_sequences_delivery_login ON hookstride_data.recovery_notice_sequences;
  DROP TRIGGER recovery_notices_delivery_login ON hookstride_data.recovery_notices;
  DROP TRIGGER circuits_delivery_login ON hookstride_data.destination_circuits;
  DROP TRIGGER dispatch_limits_delivery_login ON hookstride_data.destination_dispatch_limits;
  DROP TRIGGER permits_delivery_login ON hookstride_data.destination_permits;
  DROP TRIGGER destination_publisher_login ON hookstride_data.destination_delivery;
  DROP TRIGGER event_delivery_login ON hookstride_data.events;
  DROP TRIGGER attempt_delivery_login ON hookstride_data.delivery_attempts;
  DROP TRIGGER outbox_delivery_claim_login ON hookstride_data.delivery_outbox;
  DROP TRIGGER projects_delivery_authority_guard ON hookstride_data.projects;
  DROP FUNCTION hookstride_data.check_delivery_claim_login();
  DROP FUNCTION hookstride_data.check_delivery_authority_change();
  DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid,name,name,bigint);
  DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(uuid,name,name,uuid,uuid,bigint,uuid);
  DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(uuid,name,name,bigint,uuid,uuid,bigint,uuid);
  DROP TABLE hookstride_data.compatible_delivery_logins;
  ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope,
  DROP COLUMN delivery_authority_allocation_id,DROP COLUMN delivery_authority_grant_epoch,
  DROP COLUMN delivery_authority_handoff_epoch,DROP COLUMN delivery_authority_epoch,
  DROP COLUMN delivery_publisher_login,DROP COLUMN delivery_authority_login;`, pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Error(err)
		}
	})
	owner := postgresStore{admin}
	tenant, other := seedTenant(t, ctx, admin, 20), seedTenant(t, ctx, admin, 20)
	first, second := seedDelivery(t, ctx, owner, tenant), seedDelivery(t, ctx, owner, tenant)
	otherEvent := seedDelivery(t, ctx, owner, other)
	role := "posture_worker_" + strings.ReplaceAll(tenant.project, "-", "")
	publisher := "posture_pub_" + strings.ReplaceAll(tenant.project, "-", "")
	login := claimFixtureRole(t, ctx, admin, role, false)
	_ = claimFixtureRole(t, ctx, admin, publisher, true)
	runtime := newRuntimePool(ctx, login.Config(), 2, "1")
	t.Cleanup(runtime.Close)
	var handoff, otherHandoff string
	if err := admin.QueryRow(ctx, "SELECT gen_random_uuid()::text,gen_random_uuid()::text").Scan(&handoff, &otherHandoff); err != nil {
		t.Fatal(err)
	}
	// Synthetic operator-directed commission, both projects use distinct handoffs.
	for _, scope := range []struct{ project, handoff string }{{tenant.project, handoff}, {other.project, otherHandoff}} {
		exec(`UPDATE hookstride_data.projects SET delivery_authority_login=$2::regrole::oid,delivery_publisher_login=$3::regrole::oid,
    delivery_authority_epoch=1,delivery_authority_allocation_id=gen_random_uuid(),delivery_authority_grant_epoch=1,
    delivery_authority_handoff_epoch=$4::uuid,config_expires_at=now()+interval '5 minutes' WHERE id=$1::uuid`, scope.project, role, publisher, scope.handoff)
	}
	token := "whdr_" + strings.Repeat("a", 64)
	otherToken := "whdr_" + strings.Repeat("b", 64)
	for _, scope := range []struct{ project, token string }{{tenant.project, token}, {other.project, otherToken}} {
		digest := sha256.Sum256([]byte(scope.token + "\x00" + scope.project))
		exec("INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1,$2)", scope.project, digest[:])
	}
	handler := api{reads: owner, publicV2API: true, publicProjectAPI: true}.routes()
	request := func(project, key, handoff, path string, expected int) deliverySecurityPosture {
		t.Helper()
		req := httptest.NewRequest("GET", path+"?handoff="+handoff, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("status %d want %d: %s", w.Code, expected, w.Body.String())
		}
		var outcome deliverySecurityPosture
		if expected == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), &outcome); err != nil {
				t.Fatal(err)
			}
			if w.Header().Get("Cache-Control") != "no-store" {
				t.Fatal("posture response cacheable")
			}
			if outcome.Project != project || outcome.Environment != "production" {
				t.Fatal(outcome)
			}
		}
		return outcome
	}
	path := "/api/v1/delivery-security/"
	unknown := func(value deliverySecurityPosture) {
		t.Helper()
		if value.RuntimeVerification != "not_attested" || value.ObservedAt != nil {
			t.Fatal(value)
		}
	}
	unknown(request(tenant.project, token, handoff, path, 200))
	request(other.project, token, otherHandoff, path, 401)
	request(tenant.project, tenant.key, handoff, path, 401)
	request(tenant.project, token, otherHandoff, path, 401)
	request(tenant.project, token, handoff, "/api/v2/delivery-security/", 404)
	request(tenant.project, token, handoff, "/go"+path, 404)
	// Direct owner-supplied fake authority/observation fields never become a receipt.
	exec(`INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,
  security_policy_version,security_project_id,security_authority_epoch,security_authority_login,security_handoff_epoch,security_observed_at)
  VALUES($1,99,'failed',1,1,1,$2,1,$3::regrole::oid,$4,now())`, otherEvent, tenant.project, role, handoff)
	unknown(request(other.project, otherToken, otherHandoff, path, 200))
	unknown(request(tenant.project, token, handoff, path, 200))
	var connects atomic.Int32
	proxyServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "CONNECT" {
			t.Error("unexpected direct receiver request")
		}
		connects.Add(1)
		w.WriteHeader(http.StatusForbidden)
	}))
	defer proxyServer.Close()
	proxy, err := url.Parse(proxyServer.URL)
	if err != nil {
		t.Fatal(err)
	}
	worker := deliveryWorker{store: postgresStore{runtime}, target: deliveryTarget{scope: destinationScope{tenant.project, tenant.endpoints[0]}, url: "https://receipt-fixture.invalid/", secret: []byte("fixture")}, client: deliveryReceiverClient(proxy, 1), commissioned: true, networkIsolationChecked: true}
	defer worker.client.CloseIdleConnections()
	// Real ordinary HTTP attempts use the local filtered CONNECT fixture; no external destination.
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, true)
	if connects.Load() != 2 {
		t.Fatalf("expected two proxy attempts, got %d", connects.Load())
	}
	got := request(tenant.project, token, handoff, path, 200)
	if got.RuntimeVerification != "recent_worker_observation" || got.ObservedAt == nil || time.Since(*got.ObservedAt) > time.Minute {
		t.Fatal(got)
	}
	var count int
	var bad int
	if err := admin.QueryRow(ctx, `SELECT count(*) FILTER(WHERE security_policy_version=1),count(*) FILTER(WHERE failure_type IS DISTINCT FROM 'network_policy') FROM hookstride_data.delivery_attempts WHERE event_id=ANY($1::uuid[])`, []string{first, second}).Scan(&count, &bad); err != nil || count != 1 || bad != 0 {
		t.Fatalf("sample receipt count=%d unexpected failure=%d err=%v", count, bad, err)
	}
	unknown(request(other.project, otherToken, otherHandoff, path, 200))
	exec("UPDATE hookstride_data.delivery_attempts SET security_observed_at=now()-interval '16 minutes' WHERE security_project_id=$1", tenant.project)
	unknown(request(tenant.project, token, handoff, path, 200))
	exec("UPDATE hookstride_data.delivery_attempts SET security_observed_at=now() WHERE security_project_id=$1", tenant.project)
	exec("UPDATE hookstride_data.projects SET delivery_authority_epoch=2 WHERE id=$1", tenant.project)
	unknown(request(tenant.project, token, handoff, path, 200))
	// A stale handoff cannot authorize even the advisory read.
	exec("UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=gen_random_uuid() WHERE id=$1", tenant.project)
	request(tenant.project, token, handoff, path, 401)
}
