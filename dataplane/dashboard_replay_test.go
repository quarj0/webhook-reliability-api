package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestDashboardReplayPrivateCommissionedScopeAndMetering(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	// Isolated database test only; the real commissioning schema and grant
	// guard are used, not a simulated project/role identity.
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := pool.Exec(end, `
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
			  DROP COLUMN delivery_publisher_login,DROP COLUMN delivery_authority_login;`, pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Error(err)
		}
	})
	owner, other := seedTenant(t, ctx, pool, 10), seedTenant(t, ctx, pool, 10)
	independent := seedTenant(t, ctx, pool, 10)
	failed, delivered, foreign := seedDelivery(t, ctx, store, owner), seedDelivery(t, ctx, store, owner), seedDelivery(t, ctx, store, other)
	independentFailed := seedDelivery(t, ctx, store, independent)
	exec("UPDATE hookstride_data.events SET status='failed' WHERE id=ANY($1::text[]::uuid[])", []string{failed, foreign, independentFailed})
	exec("UPDATE hookstride_data.events SET status='delivered' WHERE id=$1", delivered)
	exec("DELETE FROM hookstride_data.delivery_outbox WHERE event_id=ANY($1::text[]::uuid[])", []string{failed, delivered, foreign, independentFailed})
	workspace := "11111111-1111-4111-8111-111111111111"
	allocation := "22222222-2222-4222-8222-222222222222"
	handoff := "33333333-3333-4333-8333-333333333333"
	independentWorkspace := "77777777-7777-4777-8777-777777777777"
	independentAllocation := "88888888-8888-4888-8888-888888888888"
	independentHandoff := "99999999-9999-4999-8999-999999999999"
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		for _, stmt := range []string{
			"DELETE FROM hookstride_data.dashboard_replay_keys WHERE workspace_id=$1",
			"DELETE FROM hookstride_data.workspace_intake_grant_projects gp USING hookstride_data.workspace_intake_grants g WHERE gp.allocation_id=g.allocation_id AND g.workspace_id=$1",
			"DELETE FROM hookstride_data.workspace_intake_projects WHERE workspace_id=$1",
			"DELETE FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1",
		} {
			for _, tenant := range []string{workspace, independentWorkspace} {
				if _, err := pool.Exec(end, stmt, tenant); err != nil {
					t.Error(err)
				}
			}
		}
	})
	exec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
	  VALUES($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,50,3,clock_timestamp()+interval '1 hour',$2,1)`, workspace, allocation)
	exec(`INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$3),($2,$3)`, owner.project, other.project, workspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) VALUES($1,$2),($1,$3)`, allocation, owner.project, other.project)
	exec(`UPDATE hookstride_data.projects SET delivery_authority_login=current_user::regrole::oid,
	  delivery_publisher_login=current_user::regrole::oid,delivery_authority_epoch=1,
	  delivery_authority_allocation_id=$2,delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=$3,
	  config_generation=1,config_expires_at=clock_timestamp()+interval '1 hour'
	  WHERE id=ANY($1::text[]::uuid[])`, []string{owner.project, other.project}, allocation, handoff)
	token := "whrr_" + strings.Repeat("a", 64)
	scope := dashboardReplayScope{owner.project, workspace, handoff}
	digest := sha256.Sum256([]byte(token + "\x00" + scope.project + "\x00" + scope.workspace + "\x00" + scope.handoff))
	publish := func(bulk bool) {
		exec(`INSERT INTO hookstride_data.dashboard_replay_keys(project_id,workspace_id,handoff_epoch,generation,digest,bulk_allowed,expires_at)
	    VALUES($1,$2,$3,1,$4,$5,clock_timestamp()+interval '1 hour')
	    ON CONFLICT(project_id) DO UPDATE SET digest=excluded.digest,generation=excluded.generation,bulk_allowed=excluded.bulk_allowed,expires_at=excluded.expires_at`, scope.project, scope.workspace, scope.handoff, digest[:], bulk)
	}
	publish(false)
	// A second unrelated workspace gets the same plan capability under the
	// same global installation, but independently bound authority/metering.
	exec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
	  VALUES($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,50,1,clock_timestamp()+interval '1 hour',$2,1)`, independentWorkspace, independentAllocation)
	exec(`INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)`, independent.project, independentWorkspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) VALUES($1,$2)`, independentAllocation, independent.project)
	exec(`UPDATE hookstride_data.projects SET delivery_authority_login=current_user::regrole::oid,
	  delivery_publisher_login=current_user::regrole::oid,delivery_authority_epoch=1,
	  delivery_authority_allocation_id=$2,delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=$3,
	  config_generation=1,config_expires_at=clock_timestamp()+interval '1 hour'
	  WHERE id=$1`, independent.project, independentAllocation, independentHandoff)
	independentToken := "whrr_" + strings.Repeat("c", 64)
	independentScope := dashboardReplayScope{independent.project, independentWorkspace, independentHandoff}
	independentDigest := sha256.Sum256([]byte(independentToken + "\x00" + independentScope.project + "\x00" + independentScope.workspace + "\x00" + independentScope.handoff))
	exec(`INSERT INTO hookstride_data.dashboard_replay_keys(project_id,workspace_id,handoff_epoch,generation,digest,bulk_allowed,expires_at)
	  VALUES($1,$2,$3,1,$4,false,clock_timestamp()+interval '1 hour')`, independentScope.project, independentScope.workspace, independentScope.handoff, independentDigest[:])
	admission := newProjectAdmission(4, 8, store.resolveAdmissionProject)
	handler := api{writes: store, reads: store, admission: admission, publicV2API: true,
		publicProjectAPI: true, dashboardReplayAuthorization: store.resolveDashboardReplayProject}.routes()
	const single = privateReplayV2Base + "single/"
	const bulk = privateReplayV2Base + "bulk/"
	const capability = privateReplayV2Base + "capability/"
	request := func(h http.Handler, method, path, key string, s dashboardReplayScope, idem string, ids ...string) *httptest.ResponseRecorder {
		var body string
		if method == "POST" {
			raw, _ := json.Marshal(map[string]any{"event_ids": ids})
			body = string(raw)
		}
		r := httptest.NewRequest(method, path, strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer "+key)
		r.Header.Set("X-Hookstride-Project", s.project)
		r.Header.Set("X-Hookstride-Workspace", s.workspace)
		r.Header.Set("X-Hookstride-Handoff", s.handoff)
		r.Header.Set("Idempotency-Key", idem)
		response := httptest.NewRecorder()
		h.ServeHTTP(response, r)
		if (response.Header().Get(privateReplayV2Marker) == "1") != strings.HasPrefix(path, privateReplayV2Base) {
			t.Fatalf("wrong private replay route marker for %s: %s", path, response.Header())
		}
		return response
	}
	assert := func(want int, got *httptest.ResponseRecorder) {
		t.Helper()
		if got.Code != want {
			t.Fatalf("status=%d want=%d body=%s", got.Code, want, got.Body)
		}
	}
	id1 := "44444444-4444-4444-8444-444444444444"
	id2 := "55555555-5555-4555-8555-555555555555"
	id3 := "66666666-6666-4666-8666-666666666666"
	assert(401, request(handler, "POST", single, owner.key, scope, id1, failed))
	scoped := "whrks_" + strings.ReplaceAll(owner.project, "-", "")[:16] + "_" + strings.Repeat("z", 43)
	scopedRaw := sha256.Sum256([]byte(scoped))
	scopedDigest := sha256.Sum256(append([]byte("hookstride:scoped-event-key:v1\x00"), scopedRaw[:]...))
	exec(`INSERT INTO hookstride_data.api_keys(digest,project_id,scopes,expires_at)
      VALUES($1,$2,ARRAY['events:read','events:write'],clock_timestamp()+interval '5 minutes')`, scopedDigest[:], owner.project)
	assert(401, request(handler, "POST", single, scoped, scope, id1, failed))
	assert(401, request(handler, "POST", "/api/v2/events/"+failed+"/replay/", scoped, scope, id1, failed))
	_, _, err := store.accept(ctx, scopedDigest, acceptance{Scope: "replay:" + failed, Key: id1, ReplayedFrom: failed, DashboardReplay: &scope})
	if !errors.Is(err, errAuthorization) {
		t.Fatalf("Scoped event key authorized private replay: %v", err)
	}
	_, _, err = store.accept(ctx, digest, acceptance{Scope: "replay:" + failed, Key: id1, ReplayedFrom: failed, DestinationTest: true, DashboardReplay: &scope})
	if !errors.Is(err, errAuthorization) {
		t.Fatalf("Private replay implicitly authorized destination test: %v", err)
	}

	assert(401, request(handler, "POST", single, "whdr_"+strings.Repeat("b", 64), scope, id1, failed))
	assert(401, request(handler, "POST", single, token, dashboardReplayScope{other.project, workspace, handoff}, id1, foreign))
	assert(401, request(handler, "POST", single, token, dashboardReplayScope{owner.project, id2, handoff}, id1, failed))
	assert(401, request(handler, "POST", single, token, dashboardReplayScope{owner.project, workspace, id2}, id1, failed))
	assert(401, request(handler, "POST", "/api/v2/events/"+failed+"/replay/", token, scope, id1, failed))
	assert(404, request(handler, "POST", "/api/v2/dashboard/replay/", token, scope, id1, failed))
	assert(404, request(handler, "POST", "/go"+single, token, scope, id1, failed))
	assert(401, request(handler, "GET", "/api/v1/events/"+failed+"/", token, scope, id1))
	assert(404, request(handler, "POST", single, token, scope, id1, foreign))
	assert(401, request(handler, "POST", bulk, token, scope, id2, failed))
	ownerCapability := request(handler, "GET", capability, token, scope, "")
	assert(200, ownerCapability)
	independentCapability := request(handler, "GET", capability, independentToken, independentScope, "")
	assert(200, independentCapability)
	for _, capabilityResponse := range []*httptest.ResponseRecorder{ownerCapability, independentCapability} {
		var body struct {
			Single bool `json:"single"`
			Bulk   bool `json:"bulk"`
		}
		if json.Unmarshal(capabilityResponse.Body.Bytes(), &body) != nil || !body.Single || body.Bulk {
			t.Fatalf("unexpected Free capability %s", capabilityResponse.Body)
		}
	}
	assert(401, request(handler, "POST", single, token, independentScope, id1, independentFailed))
	assert(404, request(handler, "POST", single, independentToken, independentScope, id1, failed))
	assert(401, request(handler, "POST", bulk, independentToken, independentScope, id2, independentFailed))
	assert(201, request(handler, "POST", single, independentToken, independentScope, id1, independentFailed))
	assert(200, request(handler, "POST", single, independentToken, independentScope, id1, independentFailed))
	exec("UPDATE hookstride_data.dashboard_replay_keys SET bulk_allowed=true WHERE project_id=$1", independentScope.project)
	assert(200, request(handler, "POST", bulk, independentToken, independentScope, id2, independentFailed))
	assert(200, request(handler, "POST", bulk, independentToken, independentScope, id2, independentFailed))
	var independentMeter, independentReplays int
	if err := pool.QueryRow(ctx, `SELECT
	    (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1),
	    (SELECT count(*) FROM hookstride_data.events WHERE project_id=$2 AND replayed_from IS NOT NULL)`,
		independentWorkspace, independent.project).Scan(&independentMeter, &independentReplays); err != nil || independentMeter != 3 || independentReplays != 2 {
		t.Fatalf("independent tenant metering=%d replays=%d err=%v", independentMeter, independentReplays, err)
	}
	response := request(handler, "POST", single, token, scope, id1, failed)
	assert(201, response)
	repeated := request(handler, "POST", single, token, scope, id1, failed)
	assert(200, repeated)
	// Old consumers during a rolling upgrade still reuse exactly the same
	// receipt and charge; the new caller never falls back across writers.
	oldConsumer := request(handler, "POST", "/api/v1/dashboard/replay/", token, scope, id1, failed)
	assert(200, oldConsumer)
	if oldConsumer.Body.String() != repeated.Body.String() {
		t.Fatal("mixed-version receipt changed")
	}
	var first, second bulkReplayItem
	if json.Unmarshal(response.Body.Bytes(), &first) != nil || json.Unmarshal(repeated.Body.Bytes(), &second) != nil ||
		first.EventID == "" || first.EventID == failed || first.EventID != second.EventID {
		t.Fatal("replay receipt was not stable")
	}
	if strings.Contains(response.Body.String(), "payload") {
		t.Fatal("private replay returned event content")
	}
	publish(true)
	batch := request(handler, "POST", bulk, token, scope, id2, failed, delivered, foreign)
	assert(200, batch)
	var result struct {
		Results []bulkReplayItem `json:"results"`
	}
	if json.Unmarshal(batch.Body.Bytes(), &result) != nil || len(result.Results) != 3 ||
		result.Results[0].Status != 201 || result.Results[1].Status != 409 || result.Results[2].Status != 404 {
		t.Fatalf("unexpected partial bulk receipts: %s", batch.Body)
	}
	assert(200, request(handler, "POST", bulk, token, scope, id2, failed, delivered, foreign))
	// Force revocation after admission resolution. The actual acceptance must
	// re-read the key in its transaction and reject without charging.
	revoked := api{writes: store, reads: store, admission: admission, dashboardReplayAuthorization: func(c context.Context, d [32]byte, s dashboardReplayScope, b bool) (string, error) {
		project, err := store.resolveDashboardReplayProject(c, d, s, b)
		if err == nil {
			exec("DELETE FROM hookstride_data.dashboard_replay_keys WHERE project_id=$1", scope.project)
		}
		return project, err
	}}.routes()
	assert(401, request(revoked, "POST", single, token, scope, id3, failed))
	publish(true)
	exec("UPDATE hookstride_data.dashboard_replay_keys SET generation=0 WHERE project_id=$1", scope.project)
	assert(401, request(handler, "POST", single, token, scope, id3, failed))
	publish(true)
	exec("UPDATE hookstride_data.dashboard_replay_keys SET expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1", scope.project)
	assert(401, request(handler, "POST", single, token, scope, id3, failed))
	publish(true)
	exec("UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp() WHERE workspace_id=$1", workspace)
	assert(401, request(handler, "POST", single, token, scope, id3, failed))
	var usage, meter, replays int
	if err := pool.QueryRow(ctx, `SELECT
	  (SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id=$1),
	  (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$2),
	  (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND replayed_from IS NOT NULL)`, scope.project, workspace).Scan(&usage, &meter, &replays); err != nil || usage != 4 || meter != 5 || replays != 2 {
		t.Fatalf("unexpected manual charges usage=%d meter=%d replay rows=%d error=%v", usage, meter, replays, err)
	}
}
