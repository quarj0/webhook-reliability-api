package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Candidate schema is embedded ONLY in this disposable test binary.
//
//go:embed experimental/payload_meter_and_retention_budget.sql
var candidatePayloadSQL string

func installCandidatePayloadSchema(t *testing.T, ctx context.Context, pool *pgxpool.Pool) {
	t.Helper()
	if _, err := pool.Exec(ctx, candidatePayloadSQL, pgx.QueryExecModeSimpleProtocol); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_, err := pool.Exec(context.Background(), `
		DROP TRIGGER candidate_retained_payload_insert ON hookstride_data.events;
		DROP TRIGGER candidate_retained_payload_update ON hookstride_data.events;
		DROP TRIGGER candidate_retained_payload_delete ON hookstride_data.events;
		DROP FUNCTION hookstride_data.candidate_account_retained_payload();
		DROP FUNCTION hookstride_data.candidate_create_empty_retention_budget(uuid,uuid,uuid,bigint);
		DROP FUNCTION hookstride_data.candidate_attach_empty_retention_project(uuid,uuid,uuid);
		DROP FUNCTION hookstride_data.candidate_meter_payload(uuid,uuid,uuid,text,text,bytea,integer);
		DROP TABLE hookstride_data.candidate_retained_payload_rows,hookstride_data.candidate_retained_project_baseline,
		  hookstride_data.candidate_retained_budgets,hookstride_data.candidate_payload_meter_receipts,
		  hookstride_data.candidate_payload_monthly_usage,hookstride_data.candidate_payload_lots;
		DROP FUNCTION hookstride_data.candidate_payload_lot_terms_immutable();
        DROP FUNCTION hookstride_data.candidate_payload_receipt_immutable();
		`, pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Errorf("candidate schema cleanup: %v", err)
		}
	})
}
func candidateFixtureWorkspace(t *testing.T, ctx context.Context, pool *pgxpool.Pool, tenants ...testTenant) string {
	t.Helper()
	var workspace string
	if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text").Scan(&workspace); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
	INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
	VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,10000,now()+interval '1 day')
	`, workspace); err != nil {
		t.Fatal(err)
	}
	for _, tenant := range tenants {
		if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", tenant.project, workspace); err != nil {
			t.Fatal(err)
		}
	}
	return workspace
}
func candidateFixtureLot(t *testing.T, ctx context.Context, pool *pgxpool.Pool, workspace, policy string, units int) string {
	t.Helper()
	var lot string
	if err := pool.QueryRow(ctx, `
	INSERT INTO hookstride_data.candidate_payload_lots(workspace_id,lot_id,approved_offer_id,unit_policy,allocated_units,expires_at)
	VALUES($1::uuid,gen_random_uuid(),gen_random_uuid(),$2,$3,now()+interval '1 day') RETURNING lot_id::text
	`, workspace, policy, units).Scan(&lot); err != nil {
		t.Fatal(err)
	}
	return lot
}

const candidateMeterCall = "SELECT accepted_events,credit_units,duplicate FROM hookstride_data.candidate_meter_payload($1::uuid,$2::uuid,$3::uuid,$4,$5,$6,$7)"

func TestCandidateMeterMixedLotsIdempotencyAndRollback(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	installCandidatePayloadSchema(t, ctx, pool)
	owner, foreign := seedTenant(t, ctx, pool, 100), seedTenant(t, ctx, pool, 100)
	workspace := candidateFixtureWorkspace(t, ctx, pool, owner)
	foreignWorkspace := candidateFixtureWorkspace(t, ctx, pool, foreign)
	oldLot := candidateFixtureLot(t, ctx, pool, workspace, "event-v1", 5)
	newLot := candidateFixtureLot(t, ctx, pool, workspace, "payload-64kib-v1", 8)
	hash := sha256.Sum256([]byte("payload-fixture"))
	call := func(work, project, lot, key string, length int, wantUnits int, wantDuplicate bool) {
		t.Helper()
		var count, units int
		var duplicate bool
		if err := pool.QueryRow(ctx, candidateMeterCall, work, project, lot, "fixture", key, hash[:], length).Scan(&count, &units, &duplicate); err != nil || count != 1 || units != wantUnits || duplicate != wantDuplicate {
			t.Fatalf("meter count=%d units=%d duplicate=%v err=%v", count, units, duplicate, err)
		}
	}
	call(workspace, owner.project, oldLot, "legacy", 262144, 1, false)
	call(workspace, owner.project, newLot, "new", 262144, 4, false)
	call(workspace, owner.project, newLot, "legacy", 262144, 1, true)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.candidate_payload_lots SET unit_policy='payload-64kib-v1' WHERE lot_id=$1::uuid", oldLot); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("immutable purchased terms: %v", err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.candidate_payload_meter_receipts SET charged_units=4 WHERE project_id=$1::uuid AND acceptance_key='legacy'", owner.project); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("immutable receipt: %v", err)
	}
	var publicExecutable, publicWritable bool
	if err := pool.QueryRow(ctx, `
	SELECT EXISTS(SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) acl
	    WHERE p.oid='hookstride_data.candidate_meter_payload(uuid,uuid,uuid,text,text,bytea,integer)'::regprocedure
	      AND acl.grantee=0 AND acl.privilege_type='EXECUTE'),
	EXISTS(SELECT 1 FROM pg_class c CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) acl
	    WHERE c.oid='hookstride_data.candidate_payload_lots'::regclass AND acl.grantee=0)
	`).Scan(&publicExecutable, &publicWritable); err != nil || publicExecutable || publicWritable {
		t.Fatalf("candidate public access %v %v %v", publicExecutable, publicWritable, err)
	}

	if _, err := pool.Exec(ctx, candidateMeterCall, foreignWorkspace, owner.project, newLot, "fixture", "foreign", hash[:], 1); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("foreign workspace: %v", err)
	}
	changed := sha256.Sum256([]byte("changed"))
	if _, err := pool.Exec(ctx, candidateMeterCall, workspace, owner.project, oldLot, "fixture", "legacy", changed[:], 1); !claimAuthoritySQLState(err, "HSL09") {
		t.Fatalf("same key changed data: %v", err)
	}
	// Debit and actual legacy event/outbox/receipt can be in one outer
	// transaction, but neither an exhausted lot nor a rolled back tx may
	// create a second acceptance or change the legacy production meter.
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	apiKey := sha256.Sum256([]byte(owner.key))
	var p, event *string
	var active bool
	var acceptedAt any
	if err = tx.QueryRow(ctx, singleStatement, apiKey[:], owner.endpoints[0], "rollback-event", hash[:], "fixture", json.RawMessage(`{}`)).Scan(&p, &active, &event, &acceptedAt); err != nil || event == nil {
		t.Fatalf("acceptance seed: %v", err)
	}
	if _, err = tx.Exec(ctx, candidateMeterCall, workspace, owner.project, newLot, "fixture", "rollback-event", hash[:], 262144); err != nil {
		t.Fatal(err)
	}
	if err = tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	var events, receipts, credits, legacyUse, oldUse, newUse int
	if err = pool.QueryRow(ctx, `
	SELECT
	(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
	(SELECT count(*) FROM hookstride_data.candidate_payload_meter_receipts WHERE project_id=$1::uuid),
	(SELECT credit_units FROM hookstride_data.candidate_payload_monthly_usage WHERE project_id=$1::uuid),
	(SELECT COALESCE(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
	(SELECT consumed_units FROM hookstride_data.candidate_payload_lots WHERE lot_id=$2::uuid),
	(SELECT consumed_units FROM hookstride_data.candidate_payload_lots WHERE lot_id=$3::uuid)
	`, owner.project, oldLot, newLot).Scan(&events, &receipts, &credits, &legacyUse, &oldUse, &newUse); err != nil || events != 0 || receipts != 2 || credits != 5 || legacyUse != 0 || oldUse != 1 || newUse != 4 {
		t.Fatalf("rollback drift: %d %d %d %d %d %d %v", events, receipts, credits, legacyUse, oldUse, newUse, err)
	}
	// Exhausted lot cannot create an immutable receipt.
	call(workspace, owner.project, newLot, "new-second", 262144, 4, false)
	if _, err = pool.Exec(ctx, candidateMeterCall, workspace, owner.project, newLot, "fixture", "insufficient", hash[:], 1); !claimAuthoritySQLState(err, "HS429") {
		t.Fatalf("exhaustion: %v", err)
	}
	var leaked int
	if err = pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.candidate_payload_meter_receipts WHERE project_id=$1::uuid AND acceptance_key='insufficient'", owner.project).Scan(&leaked); err != nil || leaked != 0 {
		t.Fatalf("leaked receipt %d %v", leaked, err)
	}
}

func TestCandidateMeterConcurrentReceiptChoosesOneImmutableLot(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	installCandidatePayloadSchema(t, ctx, pool)
	owner := seedTenant(t, ctx, pool, 100)
	workspace := candidateFixtureWorkspace(t, ctx, pool, owner)
	lots := []string{candidateFixtureLot(t, ctx, pool, workspace, "event-v1", 8), candidateFixtureLot(t, ctx, pool, workspace, "payload-64kib-v1", 8)}
	hash := sha256.Sum256([]byte("same"))
	type result struct {
		count, units int
		duplicate    bool
		err          error
	}
	ch := make(chan result, 2)
	var wg sync.WaitGroup
	for _, lot := range lots {
		wg.Add(1)
		go func() {
			defer wg.Done()
			var r result
			r.err = pool.QueryRow(ctx, candidateMeterCall, workspace, owner.project, lot, "fixture", "race", hash[:], 262144).Scan(&r.count, &r.units, &r.duplicate)
			ch <- r
		}()
	}
	wg.Wait()
	close(ch)
	var duplicates, totalUnits, events int
	for r := range ch {
		if r.err != nil || r.count != 1 || (r.units != 1 && r.units != 4) {
			t.Fatalf("result %+v", r)
		}
		if r.duplicate {
			duplicates++
		} else {
			events++
			totalUnits += r.units
		}
	}
	var ledgerEvents, ledgerUnits, consumed int
	if err := pool.QueryRow(ctx, `
	SELECT u.event_count,u.credit_units,(SELECT sum(l.consumed_units) FROM hookstride_data.candidate_payload_lots l WHERE l.workspace_id=$2::uuid)
	FROM hookstride_data.candidate_payload_monthly_usage u WHERE u.project_id=$1::uuid
	`, owner.project, workspace).Scan(&ledgerEvents, &ledgerUnits, &consumed); err != nil || duplicates != 1 || events != 1 || ledgerEvents != 1 || ledgerUnits != totalUnits || consumed != totalUnits {
		t.Fatalf("race accounting %d %d %d %d %d %v", duplicates, events, ledgerEvents, ledgerUnits, consumed, err)
	}
}

func candidateHTTP(t *testing.T, h http.Handler, tenant testTenant, key, path string, input any, want int) *httptest.ResponseRecorder {
	t.Helper()
	body, err := json.Marshal(input)
	if err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequest("POST", path, bytes.NewReader(body))
	r.Header.Set("Authorization", "Bearer "+tenant.key)
	r.Header.Set("Idempotency-Key", key)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != want {
		t.Fatalf("%s returned %d want %d: %.512s", path, w.Code, want, w.Body.String())
	}
	return w
}

func TestCandidateRetainedCapActualAdmissionAndPrune(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	installCandidatePayloadSchema(t, ctx, pool)
	owner, sibling, foreign := seedTenant(t, ctx, pool, 100), seedTenant(t, ctx, pool, 100), seedTenant(t, ctx, pool, 100)
	workspace := candidateFixtureWorkspace(t, ctx, pool, owner, sibling)
	_ = candidateFixtureWorkspace(t, ctx, pool, foreign)
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.candidate_create_empty_retention_budget($1::uuid,gen_random_uuid(),gen_random_uuid(),64)`, workspace); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	handler := (api{publicV2API: true, publicProjectAPI: true, reads: store, writes: store}).routes()
	payload := json.RawMessage(`{"data":"abcdefghijklmnopqrstuvwxy"}`)
	var logical int
	if err := pool.QueryRow(ctx, "SELECT octet_length($1::jsonb::text)", payload).Scan(&logical); err != nil || logical <= 32 || logical > 64 {
		t.Fatalf("fixture length %d %v", logical, err)
	}
	// Fanout consists of two materialized retained rows; it must roll back
	// both when their sum exceeds capacity (no receipt or usage survives).
	w := candidateHTTP(t, handler, owner, "fanout", "/api/v2/events/fanout/", fanoutRequest{Endpoints: owner.endpoints, Type: "fixture", Payload: payload}, 503)
	if !strings.Contains(w.Body.String(), "RETAINED_CAPACITY_UNAVAILABLE") || w.Header().Get("Retry-After") != "60" {
		t.Fatalf("bad retryable response: %s", w.Body.String())
	}
	item := delivery{owner.endpoints[0], "fixture", payload}
	candidateHTTP(t, handler, owner, "accepted", "/api/v2/events/", item, 201)
	candidateHTTP(t, handler, owner, "accepted", "/api/v2/events/", item, 200)
	candidateHTTP(t, handler, sibling, "full", "/api/v2/events/", delivery{sibling.endpoints[0], "fixture", payload}, 503)
	candidateHTTP(t, handler, foreign, "unrelated", "/api/v2/events/", delivery{foreign.endpoints[0], "fixture", payload}, 201)
	var used, rows, receipts, accepted int
	if err := pool.QueryRow(ctx, `
	SELECT b.used_payload_bytes,(SELECT count(*) FROM hookstride_data.candidate_retained_payload_rows r WHERE r.workspace_id=b.workspace_id),
	(SELECT count(*) FROM hookstride_data.acceptance_receipts r WHERE r.project_id=$1::uuid),
	(SELECT COALESCE(sum(u.accepted),0) FROM hookstride_data.monthly_usage u WHERE u.project_id=$1::uuid)
	FROM hookstride_data.candidate_retained_budgets b WHERE b.workspace_id=$2::uuid
	`, owner.project, workspace).Scan(&used, &rows, &receipts, &accepted); err != nil || used != logical || rows != 1 || receipts != 1 || accepted != 1 {
		t.Fatalf("ledger drift used=%d rows=%d receipts=%d accepted=%d %v", used, rows, receipts, accepted, err)
	}
	// Explicit ordinary terminal retention is the only removal here; the
	// capacity guard never prunes or changes an already accepted payload.
	if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid", owner.project); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET status='failed',created_at=now()-interval '8 days' WHERE project_id=$1::uuid", owner.project); err != nil {
		t.Fatal(err)
	}
	if n, _, err := pruneDeliveryHistory(ctx, pool, owner.project); err != nil || n != 1 {
		t.Fatalf("retention %d %v", n, err)
	}
	candidateHTTP(t, handler, owner, "accepted", "/api/v2/events/", item, 200)
	candidateHTTP(t, handler, sibling, "full", "/api/v2/events/", delivery{sibling.endpoints[0], "fixture", payload}, 201)
}

func TestCandidateRetainedCapConcurrentWorkspaceAndHistoricalGuard(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	installCandidatePayloadSchema(t, ctx, pool)
	owner, sibling := seedTenant(t, ctx, pool, 100), seedTenant(t, ctx, pool, 100)
	workspace := candidateFixtureWorkspace(t, ctx, pool, owner, sibling)
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.candidate_create_empty_retention_budget($1::uuid,gen_random_uuid(),gen_random_uuid(),64)`, workspace); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	payload := json.RawMessage(`{"data":"abcdefghijklmnopqrstuvwxy"}`)
	ch := make(chan error, 2)
	for _, tenant := range []testTenant{owner, sibling} {
		go func() {
			_, _, err := store.accept(ctx, sha256.Sum256([]byte(tenant.key)), acceptance{
				Key: "candidate-race", Scope: tenant.endpoints[0], WithDetail: true, Fingerprint: sha256.Sum256(payload),
				Deliveries: []delivery{{tenant.endpoints[0], "fixture", payload}},
			})
			ch <- err
		}()
	}
	var accepted, rejected int
	for range 2 {
		err := <-ch
		if err == nil {
			accepted++
		} else if claimAuthoritySQLState(err, "HSB11") || claimAuthoritySQLState(err, "HSB12") {
			rejected++
		} else {
			t.Fatal(err)
		}
	}
	var count, ledgerCount int
	var used int
	if err := pool.QueryRow(ctx, `
	SELECT b.used_payload_bytes,
	(SELECT count(*) FROM hookstride_data.events WHERE project_id IN($2::uuid,$3::uuid)),
	(SELECT count(*) FROM hookstride_data.candidate_retained_payload_rows WHERE workspace_id=b.workspace_id)
	FROM hookstride_data.candidate_retained_budgets b WHERE b.workspace_id=$1::uuid
	`, workspace, owner.project, sibling.project).Scan(&used, &count, &ledgerCount); err != nil || accepted != 1 || rejected != 1 || count != 1 || ledgerCount != 1 || used <= 32 || used > 64 {
		t.Fatalf("race drift %d %d %d %d %d %v", accepted, rejected, count, ledgerCount, used, err)
	}
	oldTenant := seedTenant(t, ctx, pool, 100)
	oldWorkspace := candidateFixtureWorkspace(t, ctx, pool, oldTenant)
	_ = seedDelivery(t, ctx, store, oldTenant)
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.candidate_create_empty_retention_budget($1::uuid,gen_random_uuid(),gen_random_uuid(),64)`, oldWorkspace); !claimAuthoritySQLState(err, "HSB11") {
		t.Fatalf("unmeasured historical cohort accepted: %v", err)
	}
}

func TestCandidateRetainedCapSignedInboundTransformAndFanout(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	installCandidatePayloadSchema(t, ctx, pool)
	owner := seedTenant(t, ctx, pool, 100)
	workspace := candidateFixtureWorkspace(t, ctx, pool, owner)
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.candidate_create_empty_retention_budget($1::uuid,gen_random_uuid(),gen_random_uuid(),100)`, workspace); err != nil {
		t.Fatal(err)
	}
	src := inboundSource{ID: owner.project, Project: owner.project, Provider: "custom", Secret: "fixture-signing-secret",
		Routes:     []inboundRoute{{Pattern: "*", Destination: owner.endpoints[0]}, {Pattern: "*", Destination: owner.endpoints[1]}},
		Transforms: map[string][]payloadField{owner.endpoints[0]: {{From: "data", To: "a"}}, owner.endpoints[1]: {{From: "data", To: "b"}}},
	}
	handler := (api{sources: map[string]inboundSource{src.ID: src}, inbound: postgresStore{pool}}).routes()
	submit := func(body string, want int) {
		t.Helper()
		r := httptest.NewRequest("POST", "/ingest/v1/"+src.ID+"/", strings.NewReader(body))
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("X-Webhook-Timestamp", stamp)
		r.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, src.Secret, stamp+"."+body))
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("signed intake %d want %d: %s", w.Code, want, w.Body.String())
		}
	}
	submit(`{"type":"fixture","id":"large","data":"`+strings.Repeat("x", 60)+`"}`, 503)
	const small = `{"type":"fixture","id":"small","data":"short"}`
	submit(small, 200)
	submit(small, 200)
	var used, actual, events, receipts, legacyUsed int
	if err := pool.QueryRow(ctx, `
	SELECT b.used_payload_bytes,
	(SELECT sum(octet_length(payload::text)) FROM hookstride_data.events WHERE project_id=$1::uuid),
	(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
	(SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1::uuid),
	(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid)
	FROM hookstride_data.candidate_retained_budgets b WHERE b.workspace_id=$2::uuid
	`, owner.project, workspace).Scan(&used, &actual, &events, &receipts, &legacyUsed); err != nil || used != actual || events != 2 || receipts != 1 || legacyUsed != 1 {
		t.Fatalf("inbound copies/receipt accounting %d %d %d %d %d %v", used, actual, events, receipts, legacyUsed, err)
	}
}

func TestCandidateRetainedCapNoWaitInversionAndCreditHoldLifecycle(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	installCandidatePayloadSchema(t, ctx, pool)
	owner, sibling := seedTenant(t, ctx, pool, 1), seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 5, owner, sibling)
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.candidate_create_empty_retention_budget($1::uuid,gen_random_uuid(),gen_random_uuid(),1024)`, workspace); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	body := func(tenant testTenant) string {
		return fmt.Sprintf(`{"endpoint":"%s","event_type":"fixture","payload":{"data":"synthetic"}}`, tenant.endpoints[0])
	}
	send := func(tenant testTenant, key string) *httptest.ResponseRecorder {
		return creditRequest(h, "POST", "/api/v2/events/", tenant.key, key, body(tenant))
	}
	readUsed := func() int {
		t.Helper()
		var used int
		if err := pool.QueryRow(ctx, "SELECT used_payload_bytes FROM hookstride_data.candidate_retained_budgets WHERE workspace_id=$1::uuid", workspace).Scan(&used); err != nil {
			t.Fatal(err)
		}
		return used
	}
	lockCap := func() pgx.Tx {
		t.Helper()
		tx, err := pool.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = tx.Exec(ctx, "SELECT budget_id FROM hookstride_data.candidate_retained_budgets WHERE workspace_id=$1::uuid FOR UPDATE", workspace); err != nil {
			tx.Rollback(ctx)
			t.Fatal(err)
		}
		return tx
	}
	// A holder of the cap can need a grant already held by another
	// transaction. That transaction must reject rather than wait for cap.
	a := lockCap()
	defer a.Rollback(ctx)
	b, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer b.Rollback(ctx)
	if _, err = b.Exec(ctx, "SELECT workspace_id FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1::uuid FOR SHARE", workspace); err != nil {
		t.Fatal(err)
	}
	busyCtx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	if _, err = b.Exec(busyCtx, `INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
	VALUES($1::uuid,$2::uuid,'fixture','{"data":"synthetic"}')`, owner.project, owner.endpoints[0]); !claimAuthoritySQLState(err, "HSB12") {
		t.Fatalf("cap wait cycle was not broken: %v", err)
	}
	if err = b.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err = a.Exec(busyCtx, "SELECT workspace_id FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1::uuid FOR UPDATE", workspace); err != nil {
		t.Fatalf("grant was blocked after rollback: %v", err)
	}
	if err = a.Rollback(ctx); err != nil {
		t.Fatal(err)
	}

	// The real grouped public path falls back to individual adjudication.
	// It returns retryable storage pressure, not credit exhaustion/hidden held work.
	a = lockCap()
	w := send(owner, "busy")
	if w.Code != 503 || !strings.Contains(w.Body.String(), "RETAINED_CAPACITY_BUSY") || w.Header().Get("Retry-After") != "1" {
		t.Fatalf("busy response %d %s", w.Code, w.Body.String())
	}
	if err = a.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 0, 0)
	var leaked int
	if err = pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid", owner.project).Scan(&leaked); err != nil || leaked != 0 || readUsed() != 0 {
		t.Fatalf("busy admission leaked rows %d %v", leaked, err)
	}

	first := creditEvent(t, send(owner, "busy"), 202)
	initial := readUsed()
	if initial <= 4 {
		t.Fatalf("held payload not measured: %d", initial)
	}
	var firstHold string
	if err = pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1::uuid", first.ID).Scan(&firstHold); err != nil {
		t.Fatal(err)
	}
	if _, err = pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=1 WHERE workspace_id=$1::uuid", workspace); err != nil {
		t.Fatal(err)
	}
	var funded bool
	if err = pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1::uuid)", firstHold).Scan(&funded); err != nil || !funded || readUsed() != initial {
		t.Fatalf("funding duplicated storage %v %v", funded, err)
	}
	second := creditEvent(t, send(sibling, "expire"), 202)
	var secondHold string
	if err = pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1::uuid", second.ID).Scan(&secondHold); err != nil {
		t.Fatal(err)
	}
	if _, err = pool.Exec(ctx, "UPDATE hookstride_data.credit_holds SET created_at=now()-interval '2 hours',expires_at=now()-interval '1 second' WHERE id=$1::uuid", secondHold); err != nil {
		t.Fatal(err)
	}
	before := readUsed()
	if before != 2*initial {
		t.Fatalf("second retained amount %d want %d", before, 2*initial)
	}
	a = lockCap()
	if _, err = pool.Exec(ctx, "SELECT hookstride_data.expire_credit_hold($1::uuid)", secondHold); !claimAuthoritySQLState(err, "HSB12") {
		t.Fatalf("expiry cap contention: %v", err)
	}
	if err = a.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	var status string
	var payloadPresent bool
	if err = pool.QueryRow(ctx, "SELECT status,payload<>'null'::jsonb FROM hookstride_data.events WHERE id=$1::uuid", second.ID).Scan(&status, &payloadPresent); err != nil || status != "held_for_credits" || !payloadPresent || readUsed() != before {
		t.Fatalf("failed expiry deleted accepted data: %s %v %v", status, payloadPresent, err)
	}
	var expired bool
	if err = pool.QueryRow(ctx, "SELECT hookstride_data.expire_credit_hold($1::uuid)", secondHold).Scan(&expired); err != nil || !expired || readUsed() != initial+4 {
		t.Fatalf("expiry accounting %v %v", expired, err)
	}
	if e := creditEvent(t, send(sibling, "expire"), 200); e.ID != second.ID || e.Status != "expired_for_credits" {
		t.Fatalf("expiry receipt changed: %+v", e)
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 0, 1)
}
