package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func seedCreditHoldWorkspace(t *testing.T, ctx context.Context, pool *pgxpool.Pool, credits, cap int, tenants ...testTenant) string {
	t.Helper()
	var workspace, allocation string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.workspace_intake_grants
		(workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
		VALUES(gen_random_uuid(),date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,$1,
		clock_timestamp()+interval '1 hour',gen_random_uuid(),1)
		RETURNING workspace_id::text,allocation_id::text`, credits).Scan(&workspace, &allocation); err != nil {
		t.Fatal(err)
	}
	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, tenant := range tenants {
		exec("UPDATE hookstride_data.projects SET monthly_limit=NULL,config_expires_at=clock_timestamp()+interval '1 hour' WHERE id=$1::uuid", tenant.project)
		exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", tenant.project, workspace)
		exec("INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) VALUES($1::uuid,$2::uuid)", allocation, tenant.project)
	}
	exec("UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=1,worker_until=clock_timestamp()+interval '10 minutes',workspace_items=$1 WHERE singleton", cap)
	t.Cleanup(func() {
		// Other tests exercise the uncommissioned runtime in the same
		// disposable database, so never leave a ready hold lease behind.
		c := context.Background()
		_, _ = pool.Exec(c, "UPDATE hookstride_data.projects SET active=false WHERE id IN (SELECT project_id FROM hookstride_data.workspace_intake_projects WHERE workspace_id=$1::uuid)", workspace)
		_, _ = pool.Exec(c, "DELETE FROM hookstride_data.events WHERE credit_hold_id IN (SELECT id FROM hookstride_data.credit_holds WHERE workspace_id=$1::uuid AND state='held')", workspace)
		_, _ = pool.Exec(c, "DELETE FROM hookstride_data.credit_holds WHERE workspace_id=$1::uuid", workspace)
		_, _ = pool.Exec(c, "UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=0,worker_until=NULL,workspace_items=1000 WHERE singleton")
	})
	return workspace
}

func creditRequest(h http.Handler, method, path, key, idem, body string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+key)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Hookstride-Accept-Held-Events", "1")
	if idem != "" {
		req.Header.Set("Idempotency-Key", idem)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func creditEvent(t *testing.T, rec *httptest.ResponseRecorder, code int) event {
	t.Helper()
	if rec.Code != code {
		t.Fatalf("HTTP %d want %d: %s", rec.Code, code, rec.Body.String())
	}
	var e event
	if err := json.Unmarshal(rec.Body.Bytes(), &e); err != nil || !uuidPattern.MatchString(e.ID) {
		t.Fatalf("invalid event: %v %s", err, rec.Body.String())
	}
	return e
}

func expectCreditCounts(t *testing.T, ctx context.Context, pool *pgxpool.Pool, workspace string, units, held, queued int) {
	t.Helper()
	var consumed, heldCount, jobs int
	err := pool.QueryRow(ctx, `
		SELECT (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1),
		(SELECT COALESCE(sum(items),0) FROM hookstride_data.credit_holds WHERE workspace_id=$1 AND state='held'),
		(SELECT count(*) FROM hookstride_data.delivery_outbox o JOIN hookstride_data.workspace_intake_projects w ON w.project_id=o.scope_project WHERE w.workspace_id=$1)
	`, workspace).Scan(&consumed, &heldCount, &jobs)
	if err != nil || consumed != units || heldCount != held || jobs != queued {
		t.Fatalf("quota/hold/jobs %d/%d/%d want %d/%d/%d: %v", consumed, heldCount, jobs, units, held, queued, err)
	}
}

func TestCreditHoldPublicIntakeReleaseExpiryAndRetry(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	a, b := seedTenant(t, ctx, pool, 1), seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 1, 2, a, b)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	body := func(tenant testTenant) string {
		return fmt.Sprintf(`{"endpoint":"%s","event_type":"fixture.created","payload":{"secret":"synthetic"}}`, tenant.endpoints[0])
	}
	send := func(tenant testTenant, idem string) *httptest.ResponseRecorder {
		return creditRequest(h, "POST", "/api/v2/events/", tenant.key, idem, body(tenant))
	}
	funded := creditEvent(t, send(a, "first"), 201)
	// Existing clients that do not understand the explicit 202 contract
	// receive the same retryable quota failure, with no durable side effect.
	legacyReq := httptest.NewRequest(http.MethodPost, "/api/v2/events/", strings.NewReader(body(a)))
	legacyReq.Header.Set("Authorization", "Bearer "+a.key)
	legacyReq.Header.Set("Content-Type", "application/json")
	legacyReq.Header.Set("Idempotency-Key", "legacy-sdk")
	legacy := httptest.NewRecorder()
	h.ServeHTTP(legacy, legacyReq)
	if legacy.Code != 429 || !strings.Contains(legacy.Body.String(), "EVENT_QUOTA_EXCEEDED") {
		t.Fatalf("legacy client received hidden hold: %d %s", legacy.Code, legacy.Body.String())
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 0, 1)
	held := creditEvent(t, send(a, "held"), 202)
	if held.Status != heldCreditStatus || held.CreditHoldExpiresAt == nil {
		t.Fatalf("missing durable hold: %+v", held)
	}
	duplicate := creditEvent(t, send(a, "held"), 200)
	if duplicate.ID != held.ID || duplicate.Status != heldCreditStatus {
		t.Fatalf("duplicate status/ID changed: %+v", duplicate)
	}
	sibling := creditEvent(t, send(b, "sibling"), 202)
	expectCreditCounts(t, ctx, pool, workspace, 1, 2, 1)
	list := creditRequest(h, "GET", "/api/v2/events/?status=held_for_credits", a.key, "", "")
	if list.Code != 200 || !strings.Contains(list.Body.String(), held.ID) || strings.Contains(list.Body.String(), sibling.ID) {
		t.Fatalf("held history scope/filters: %d %s", list.Code, list.Body.String())
	}
	stats := creditRequest(h, "GET", "/api/v2/stats/", a.key, "", "")
	if stats.Code != 200 || !strings.Contains(stats.Body.String(), `"held_for_credits":1`) {
		t.Fatalf("held stats: %d %s", stats.Code, stats.Body.String())
	}
	rejected := send(a, "full")
	if rejected.Code != 429 || rejected.Header().Get("Retry-After") == "" || !strings.Contains(rejected.Body.String(), "CREDIT_HOLD_BUFFER_FULL") {
		t.Fatalf("buffer exhaustion: %d %s", rejected.Code, rejected.Body.String())
	}
	var n int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key='full'", a.project).Scan(&n); err != nil || n != 0 {
		t.Fatalf("rejected request was recorded: %d %v", n, err)
	}
	unauth := creditRequest(h, "GET", "/api/v2/events/"+held.ID+"/", b.key, "", "")
	if unauth.Code != 404 {
		t.Fatalf("sibling project accessed held receipt: %d %s", unauth.Code, unauth.Body.String())
	}
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination) VALUES($1,$2,$3)", held.ID, a.project, a.endpoints[0]); err == nil {
		t.Fatal("unfunded event bypassed dispatch guard")
	}
	// Funded work remains queued and eligible even though the workspace is at 0.
	var fundedQueued bool
	if err := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM hookstride_data.delivery_outbox WHERE event_id=$1)", funded.ID).Scan(&fundedQueued); err != nil || !fundedQueued {
		t.Fatal("funded delivery lost during exhaustion")
	}
	var holdID, siblingID string
	if err := pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1", held.ID).Scan(&holdID); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1", sibling.ID).Scan(&siblingID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=2 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	// While existing held work has priority, unrelated new traffic cannot
	// consume this fresh top-up before reconciliation.
	if priority := send(a, "priority"); priority.Code != 429 {
		t.Fatalf("new intake bypassed existing ready holds: %d %s", priority.Code, priority.Body.String())
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 2, 1)
	// Competing funders cannot spend the top-up twice or fan out duplicate jobs.
	var wg sync.WaitGroup
	results := make(chan bool, 2)
	errs := make(chan error, 2)
	for range 2 {
		wg.Go(func() {
			var ok bool
			err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&ok)
			results <- ok
			errs <- err
		})
	}
	wg.Wait()
	close(results)
	close(errs)
	n = 0
	for ok := range results {
		if ok {
			n++
		}
	}
	for err := range errs {
		if err != nil {
			t.Fatal(err)
		}
	}
	if n != 1 {
		t.Fatalf("funding winners %d", n)
	}
	expectCreditCounts(t, ctx, pool, workspace, 2, 1, 2)
	released := creditEvent(t, send(a, "held"), 200)
	if released.ID != held.ID || released.Status != "pending" {
		t.Fatalf("funded receipt changed identity: %+v", released)
	}
	// Move only the disposable fixture's wall clock fields beyond the cutoff.
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.credit_holds SET created_at=clock_timestamp()-interval '2 hours',expires_at=clock_timestamp()-interval '1 second' WHERE id=$1`, siblingID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET credit_hold_expires_at=clock_timestamp()-interval '1 second' WHERE id=$1`, sibling.ID); err != nil {
		t.Fatal(err)
	}
	var ok bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", siblingID).Scan(&ok); err != nil || ok {
		t.Fatalf("expired event funded %v %v", ok, err)
	}
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.expire_credit_hold($1)", siblingID).Scan(&ok); err != nil || !ok {
		t.Fatalf("expiry failed %v %v", ok, err)
	}
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.expire_credit_hold($1)", siblingID).Scan(&ok); err != nil || ok {
		t.Fatalf("expiry duplicated %v %v", ok, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 2, 0, 2)
	expired := creditEvent(t, send(b, "sibling"), 200)
	if expired.ID != sibling.ID || expired.Status != "expired_for_credits" {
		t.Fatalf("expired receipt changed: %+v", expired)
	}
	detail := creditRequest(h, "GET", "/api/v2/events/"+sibling.ID+"/", b.key, "", "")
	if detail.Code != 200 || !strings.Contains(detail.Body.String(), `"payload":null`) || strings.Contains(detail.Body.String(), "synthetic") {
		t.Fatalf("expired payload exposed: %d %s", detail.Code, detail.Body.String())
	}
	if err := pool.QueryRow(ctx, `SELECT sum(expired_units) FROM hookstride_data.credit_hold_expiry_notices WHERE workspace_id=$1`, workspace).Scan(&n); err != nil || n != 1 {
		t.Fatalf("expiry notification count %d %v", n, err)
	}
	// A previous 429 never accepted its key and can safely be retried.
	fresh := creditEvent(t, send(a, "full"), 202)
	if fresh.ID == held.ID || fresh.ID == sibling.ID {
		t.Fatal("rejected receipt was reused")
	}
	expectCreditCounts(t, ctx, pool, workspace, 2, 1, 2)
}

func TestCreditHoldConcurrentWorkspaceCapacityAndDedup(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	a, b := seedTenant(t, ctx, pool, 1), seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 5, a, b)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	type outcome struct {
		code         int
		body         string
		tenant       testTenant
		key, payload string
	}
	results := make(chan outcome, 24)
	var wg sync.WaitGroup
	for i := range 24 {
		wg.Go(func() {
			tenant := a
			if i%2 == 1 {
				tenant = b
			}
			body := fmt.Sprintf(`{"endpoint":"%s","event_type":"fixture.created","payload":{"id":%d}}`, tenant.endpoints[0], i/2)
			// Each same-tenant key has one duplicate concurrent request.
			key := fmt.Sprintf("same%d", i/4)
			body = fmt.Sprintf(`{"endpoint":"%s","event_type":"fixture.created","payload":{"id":%d}}`, tenant.endpoints[0], i/4)
			rec := creditRequest(h, "POST", "/api/v2/events/", tenant.key, key, body)
			results <- outcome{rec.Code, rec.Body.String(), tenant, key, body}
		})
	}
	wg.Wait()
	close(results)
	accepted, rejected := 0, 0
	for result := range results {
		if result.code == 429 && strings.Contains(result.body, "CREDIT_HOLD_BUSY") {
			// Busy is not acceptance. Retry the same request after all
			// contenders return so the durable five-item cap is still proven.
			retry := creditRequest(h, "POST", "/api/v2/events/", result.tenant.key, result.key, result.payload)
			result.code, result.body = retry.Code, retry.Body.String()
			if strings.Contains(result.body, "CREDIT_HOLD_BUSY") {
				t.Fatal("uncontended same-key retry still reported busy")
			}
		}
		switch result.code {
		case 202:
			accepted++
		case 200:
		case 429:
			rejected++
		default:
			t.Fatalf("unexpected receipt %d %s", result.code, result.body)
		}
	}
	if accepted != 5 || rejected != 14 {
		t.Fatalf("accepted=%d rejected=%d", accepted, rejected)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 5, 0)
}

// Escape after a bounded interval if a regression reintroduces an unbounded
// wait, so the actual HTTP handler fails its assertion rather than hanging CI.
func lockCreditHoldCapacityForTest(t *testing.T, ctx context.Context, pool *pgxpool.Pool) func() {
	t.Helper()
	lock, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = lock.Exec(ctx, "SELECT singleton FROM hookstride_data.credit_hold_runtime WHERE singleton FOR UPDATE"); err != nil {
		_ = lock.Rollback(ctx)
		t.Fatal(err)
	}
	var once sync.Once
	release := func() { once.Do(func() { _ = lock.Rollback(ctx) }) }
	timer := time.AfterFunc(2*time.Second, release)
	t.Cleanup(func() { timer.Stop(); release() })
	return release
}

func TestCreditHoldAdmissionPressureDoesNotAcceptOrBlockFundedWork(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	exhausted, funded := seedTenant(t, ctx, pool, 0), seedTenant(t, ctx, pool, 0)
	exhaustedWorkspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 10, exhausted)
	fundedWorkspace := seedCreditHoldWorkspace(t, ctx, pool, 1, 10, funded)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	send := func(tenant testTenant, key string) *httptest.ResponseRecorder {
		body := fmt.Sprintf("{%q:%q,%q:%q,%q:{%q:%q}}", "endpoint", tenant.endpoints[0], "event_type", "fixture.lock", "payload", "private", "synthetic")
		return creditRequest(h, "POST", "/api/v2/events/", tenant.key, key, body)
	}
	release := lockCreditHoldCapacityForTest(t, ctx, pool)
	rejection := send(exhausted, "same-retry")
	if rejection.Code != 429 || rejection.Header().Get("Retry-After") != "1" || !strings.Contains(rejection.Body.String(), "CREDIT_HOLD_BUSY") {
		t.Fatalf("unexpected busy response %d %s", rejection.Code, rejection.Body.String())
	}
	expectCreditCounts(t, ctx, pool, exhaustedWorkspace, 0, 0, 0)
	var holds, events, receipts int
	if e := pool.QueryRow(ctx, "SELECT (SELECT count(*) FROM hookstride_data.credit_holds WHERE workspace_id=$1),(SELECT count(*) FROM hookstride_data.events WHERE project_id=$2),(SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$2)", exhaustedWorkspace, exhausted.project).Scan(&holds, &events, &receipts); e != nil || holds != 0 || events != 0 || receipts != 0 {
		t.Fatalf("busy persisted hold/event/receipt %d/%d/%d error=%v", holds, events, receipts, e)
	}
	if credited := send(funded, "ordinary-funded"); credited.Code != 201 {
		t.Fatalf("funded path touched capacity: %d %s", credited.Code, credited.Body.String())
	}
	expectCreditCounts(t, ctx, pool, fundedWorkspace, 1, 0, 1)
	_, err := pool.Exec(ctx, "SELECT singleton FROM hookstride_data.credit_hold_runtime WHERE singleton FOR UPDATE NOWAIT")
	var sqlErr interface{ SQLState() string }
	if !errors.As(err, &sqlErr) || sqlErr.SQLState() != "55P03" {
		t.Fatalf("funded request did not finish while hold capacity was still locked: %v", err)
	}
	release()
	accepted := creditEvent(t, send(exhausted, "same-retry"), 202)
	replay := creditEvent(t, send(exhausted, "same-retry"), 200)
	if accepted.ID != replay.ID || accepted.Status != heldCreditStatus || replay.Status != heldCreditStatus ||
		accepted.CreditHoldExpiresAt == nil || replay.CreditHoldExpiresAt == nil || !accepted.CreditHoldExpiresAt.Equal(*replay.CreditHoldExpiresAt) {
		t.Fatal("held retry mutated receipt")
	}
	expectCreditCounts(t, ctx, pool, exhaustedWorkspace, 0, 1, 0)
}

func TestCreditHoldWriterLaneBoundAndRelease(t *testing.T) {
	for _, v := range []struct{ writers, slots int32 }{{1, 0}, {4, 1}, {12, 2}, {48, 2}} {
		var lane creditHoldWriterLane
		var releases []func()
		for range v.slots {
			release := lane.try(v.writers)
			if release == nil {
				t.Fatalf("unexpected busy before using %d slots", v.slots)
			}
			releases = append(releases, release)
		}
		if lane.try(v.writers) != nil {
			t.Fatalf("accepted extra hold with %d writers", v.writers)
		}
		for _, release := range releases {
			release()
		}
		if v.slots > 0 {
			release := lane.try(v.writers)
			if release == nil {
				t.Fatal("lane was not returned after transaction")
			}
			release()
		}
	}
}

func TestCreditHoldWriterLaneBusyLeavesFundedAndDedupUntouched(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	exhausted, funded := seedTenant(t, ctx, pool, 0), seedTenant(t, ctx, pool, 0)
	exhaustedWorkspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 10, exhausted)
	fundedWorkspace := seedCreditHoldWorkspace(t, ctx, pool, 1, 10, funded)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	send := func(tenant testTenant, key string) *httptest.ResponseRecorder {
		body := fmt.Sprintf("{%q:%q,%q:%q,%q:{%q:%q}}", "endpoint", tenant.endpoints[0], "event_type", "fixture.lane", "payload", "data", "synthetic")
		return creditRequest(h, "POST", "/api/v2/events/", tenant.key, key, body)
	}
	first := creditEvent(t, send(exhausted, "first"), 202)
	var permits []func()
	releaseAll := func() {
		for _, release := range permits {
			release()
		}
		permits = nil
	}
	t.Cleanup(releaseAll)
	for {
		release := store.tryCreditHoldLane()
		if release == nil {
			break
		}
		permits = append(permits, release)
	}
	if len(permits) == 0 {
		t.Fatal("test fixture has no exhausted hold slot")
	}
	source := inboundSource{ID: exhausted.endpoints[1], Project: exhausted.project, Provider: "custom", Secret: "local-legacy-fixture-secret",
		Routes: []inboundRoute{{Pattern: "*", Destination: exhausted.endpoints[0]}}}
	raw := `{"id":"legacy-fixture","type":"fixture.lane","payload":{"data":"synthetic"}}`
	stamp := strconv.FormatInt(time.Now().Unix(), 10)
	mac := hmac.New(sha256.New, []byte(source.Secret))
	mac.Write([]byte(stamp + "." + raw))
	req := httptest.NewRequest(http.MethodPost, "/ingest/v1/"+source.ID+"/", strings.NewReader(raw))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Webhook-Timestamp", stamp)
	req.Header.Set("X-Webhook-Signature", "sha256="+hex.EncodeToString(mac.Sum(nil)))
	legacy := httptest.NewRecorder()
	(api{sources: map[string]inboundSource{source.ID: source}, inbound: newGroupedIntake(store)}).routes().ServeHTTP(legacy, req)
	if legacy.Code != 429 || legacy.Header().Get("Retry-After") != "60" || !strings.Contains(legacy.Body.String(), "EVENT_QUOTA_EXCEEDED") {
		t.Fatalf("source without hold authority lost the legacy quota response: %d %s", legacy.Code, legacy.Body.String())
	}
	var inboundReceipts int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1", exhausted.project).Scan(&inboundReceipts); err != nil || inboundReceipts != 0 {
		t.Fatalf("legacy quota rejection persisted receipt count=%d error=%v", inboundReceipts, err)
	}
	before := send(exhausted, "busy")
	if before.Code != 429 || !strings.Contains(before.Body.String(), "CREDIT_HOLD_BUSY") || before.Header().Get("Retry-After") != "1" {
		t.Fatalf("saturated hold lane returned %d %s", before.Code, before.Body.String())
	}
	var exists bool
	if e := pool.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key='busy')", exhausted.project).Scan(&exists); e != nil || exists {
		t.Fatalf("busy hold stored receipt %t %v", exists, e)
	}
	if again := creditEvent(t, send(exhausted, "first"), 200); again.ID != first.ID {
		t.Fatal("lane hid existing accepted receipt")
	}
	if accepted := send(funded, "funded"); accepted.Code != 201 {
		t.Fatalf("funded submit hit hold lane: %d", accepted.Code)
	}
	expectCreditCounts(t, ctx, pool, fundedWorkspace, 1, 0, 1)
	expectCreditCounts(t, ctx, pool, exhaustedWorkspace, 0, 1, 0)
	releaseAll()
	creditEvent(t, send(exhausted, "busy"), 202)
	expectCreditCounts(t, ctx, pool, exhaustedWorkspace, 0, 2, 0)
}

func TestCreditHoldSingletonBudgetDoesNotChangeCallingLockTimeout(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	seedCreditHoldWorkspace(t, ctx, pool, 0, 5, tenant)
	for _, want := range []string{"0", "2ms", "1s"} {
		t.Run(want, func(t *testing.T) {
			tx, err := pool.Begin(ctx)
			if err != nil {
				t.Fatal(err)
			}
			defer tx.Rollback(ctx)
			if _, err = tx.Exec(ctx, "SELECT set_config('lock_timeout',$1,true)", want); err != nil {
				t.Fatal(err)
			}
			if _, err = reserveCreditHold(ctx, tx, tenant.project, 1, 1, nil, 0, ""); err != nil {
				t.Fatal(err)
			}
			var got string
			if err = tx.QueryRow(ctx, "SHOW lock_timeout").Scan(&got); err != nil || got != want {
				t.Fatalf("hold changed caller timeout from %s to %s error=%v", want, got, err)
			}
		})
	}
}

func TestCreditHoldSignedInboundFanoutUnitsAndSnapshot(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 8, tenant)
	master := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{19}, 32))
	managed, err := configureRuntimeManagedInbound(pool, "", master, true, true, true, false)
	if err != nil {
		t.Fatal(err)
	}
	source := inboundSource{ID: tenant.endpoints[1], Project: tenant.project, Provider: "custom", Secret: "synthetic-strong-secret",
		Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}, {Pattern: "*", Destination: tenant.endpoints[1]}}}
	data, err := json.Marshal(source)
	if err != nil {
		t.Fatal(err)
	}
	nonce := bytes.Repeat([]byte{23}, managed.cipher.NonceSize())
	snapshot := managed.cipher.Seal(nonce, nonce, data, []byte("hookstride:go-inbound:v1:"+source.Project+":"+source.ID))
	if _, err = pool.Exec(ctx, "INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '1 hour')", source.ID, source.Project, snapshot); err != nil {
		t.Fatal(err)
	}
	if _, err = pool.Exec(ctx, "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '1 hour')", source.Project); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	h := (api{publicV2API: true, publicManagedIngress: true, managedSources: managed, inbound: newGroupedIntake(store)}).routes()
	raw := `{"id":"evt-hold-fixture","type":"billing.created","payload":{"amount":42}}`
	send := func(secret string) *httptest.ResponseRecorder {
		mac := hmac.New(sha256.New, []byte(secret))
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		mac.Write([]byte(stamp + "." + raw))
		req := httptest.NewRequest(http.MethodPost, "/ingest/v2/"+source.ID+"/", strings.NewReader(raw))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Webhook-Timestamp", stamp)
		req.Header.Set("X-Webhook-Signature", "sha256="+hex.EncodeToString(mac.Sum(nil)))
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}
	if bad := send("incorrect"); bad.Code != 401 {
		t.Fatalf("invalid signature %d %s", bad.Code, bad.Body.String())
	}
	release := lockCreditHoldCapacityForTest(t, ctx, pool)
	busy := send(source.Secret)
	if busy.Code != 429 || busy.Header().Get("Retry-After") != "1" || !strings.Contains(busy.Body.String(), "CREDIT_HOLD_BUSY") {
		t.Fatalf("signed request had an ambiguous busy acknowledgment: %d %s", busy.Code, busy.Body.String())
	}
	var busyReceipts int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1", tenant.project).Scan(&busyReceipts); err != nil || busyReceipts != 0 {
		t.Fatalf("busy signed request recorded %d receipts, error=%v", busyReceipts, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 0, 0)
	release()
	good := send(source.Secret)
	if good.Code != 202 {
		t.Fatalf("signed acceptance %d %s", good.Code, good.Body.String())
	}
	var receipt inboundResult
	if err := json.Unmarshal(good.Body.Bytes(), &receipt); err != nil || receipt.Routed != 2 || receipt.Status != heldCreditStatus {
		t.Fatalf("held inbound: %+v %v", receipt, err)
	}
	dup := send(source.Secret)
	if dup.Code != 200 || !strings.Contains(dup.Body.String(), receipt.ID) {
		t.Fatalf("duplicate signed receipt %d %s", dup.Code, dup.Body.String())
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 2, 0)
	var holdID string
	if err := pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.inbound_receipts WHERE id=$1", receipt.ID).Scan(&holdID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=1 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	var ok bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&ok); err != nil || !ok {
		t.Fatalf("inbound fanout funding %v %v", ok, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 0, 2)
}

func TestCreditHoldFundedRetriesAtZeroBalance(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 1, 3, tenant)
	store := postgresStore{pool}
	funded := seedDelivery(t, ctx, store, tenant)
	held, dup, err := store.accept(ctx, sha256.Sum256([]byte(tenant.key)),
		acceptance{AllowCreditHold: true, Deliveries: []delivery{{tenant.endpoints[0], "booking.confirmed", json.RawMessage(`{"sequence":1}`)}}})
	if err != nil || dup || len(held) != 1 || held[0].Status != heldCreditStatus {
		t.Fatalf("new hold failed %v %+v", err, held)
	}
	calls := 0
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-secret", funded, tenant.endpoints[0])
		calls++
		if calls == 1 {
			w.WriteHeader(503)
			return
		}
		w.WriteHeader(204)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{tenant.project, tenant.endpoints[0]}, url: receiver.URL, secret: []byte("fixture-secret")}, client: receiver.Client()}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, funded, 1, 503, "retry", "pending")
	makeDue(t, ctx, pool, funded)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, funded, 2, 204, "delivered", "delivered")
	runClaim(t, ctx, worker, false)
	if calls != 2 {
		t.Fatalf("unexpected receiver deliveries: %d", calls)
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 1, 0)
}

func TestCreditHoldByteLimitAndWorkerReadiness(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 10, tenant)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: store, reads: store}).routes()
	body := fmt.Sprintf(`{"endpoint":"%s","event_type":"hold.fixture","payload":{"value":"%s"}}`, tenant.endpoints[0], strings.Repeat("a", 1024))
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.credit_hold_runtime SET workspace_bytes=128 WHERE singleton"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_, _ = pool.Exec(context.Background(), "UPDATE hookstride_data.credit_hold_runtime SET workspace_bytes=16777216 WHERE singleton")
	})
	rec := creditRequest(h, "POST", "/api/v2/events/", tenant.key, "large", body)
	if rec.Code != 429 || !strings.Contains(rec.Body.String(), "CREDIT_HOLD_BUFFER_FULL") {
		t.Fatalf("byte cap not enforced: %d %s", rec.Code, rec.Body.String())
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.credit_hold_runtime SET workspace_bytes=16777216,worker_until=clock_timestamp()-interval '1 second' WHERE singleton"); err != nil {
		t.Fatal(err)
	}
	rec = creditRequest(h, "POST", "/api/v2/events/", tenant.key, "large", body)
	if rec.Code != 429 || !strings.Contains(rec.Body.String(), "EVENT_QUOTA_EXCEEDED") {
		t.Fatalf("unhealthy worker accepted: %d %s", rec.Code, rec.Body.String())
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.credit_hold_runtime SET admission_contract_version=0,worker_until=clock_timestamp()+interval '1 hour' WHERE singleton"); err != nil {
		t.Fatal(err)
	}
	rec = creditRequest(h, "POST", "/api/v2/events/", tenant.key, "large", body)
	if rec.Code != 429 {
		t.Fatalf("uncommissioned 202 contract accepted: %d %s", rec.Code, rec.Body.String())
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 0, 0)
	var count int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1", tenant.project).Scan(&count); err != nil || count != 0 {
		t.Fatalf("unaccepted byte limit persisted receipt %d %v", count, err)
	}
}

func TestCreditHoldExpiryWinsAfterWaitingForCapacityLock(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 5, tenant)
	store := postgresStore{pool}
	events, _, err := store.accept(ctx, sha256.Sum256([]byte(tenant.key)), acceptance{
		AllowCreditHold: true, Deliveries: []delivery{{tenant.endpoints[0], "fixture.race", json.RawMessage(`{"private":"synthetic"}`)}}})
	if err != nil || len(events) != 1 || events[0].Status != heldCreditStatus {
		t.Fatalf("hold failed %v", err)
	}
	var holdID string
	if err := pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1", events[0].ID).Scan(&holdID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=1 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.credit_holds SET expires_at=clock_timestamp()+interval '500 milliseconds' WHERE id=$1", holdID); err != nil {
		t.Fatal(err)
	}
	lock, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer lock.Rollback(ctx)
	if _, err = lock.Exec(ctx, "SELECT singleton FROM hookstride_data.credit_hold_runtime WHERE singleton FOR UPDATE"); err != nil {
		t.Fatal(err)
	}
	reply := make(chan error, 1)
	go func() {
		var funded bool
		err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&funded)
		if err == nil && funded {
			err = fmt.Errorf("funded after expiry while waiting on global lock")
		}
		reply <- err
	}()
	time.Sleep(800 * time.Millisecond)
	if err := lock.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if err := <-reply; err != nil {
		t.Fatal(err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 1, 0)
	var expired bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.expire_credit_hold($1)", holdID).Scan(&expired); err != nil || !expired {
		t.Fatalf("expiry failed %v %v", expired, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 0, 0)
}

func TestCreditHoldMixedFanoutDoesNotPublishPollingPositionBeforeFunding(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 8, tenant)
	store := postgresStore{pool}
	// Use the existing disposable-only transport commissioning fixture.
	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only"); err != nil {
		t.Fatal(err)
	}
	var pull string
	if err := pool.QueryRow(ctx, "INSERT INTO hookstride_data.destinations(project_id,id,transport) VALUES($1,gen_random_uuid(),'polling') RETURNING id::text", tenant.project).Scan(&pull); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		c := context.Background()
		for _, sql := range []string{
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1",
			"DELETE FROM hookstride_data.events WHERE project_id=$1 AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling')",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling'",
		} {
			if _, err := pool.Exec(c, sql, tenant.project); err != nil {
				t.Errorf("cleanup %v", err)
			}
		}
		if _, err := pool.Exec(c, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK(transport='http')"); err != nil {
			t.Errorf("restore transport fence: %v", err)
		}
	})
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET polling_admission_epoch=gen_random_uuid() WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.polling_streams(project_id,destination_id,consumer_group_limit) VALUES($1,$2,1)", tenant.project, pull); err != nil {
		t.Fatal(err)
	}
	h := (api{publicV2API: true, writes: store, reads: store}).routes()
	body := fmt.Sprintf(`{"deliveries":[{"endpoint":"%s","event_type":"hold.mixed","payload":{"kind":"pull"}},{"endpoint":"%s","event_type":"hold.mixed","payload":{"kind":"push"}}]}`, pull, tenant.endpoints[0])
	rec := creditRequest(h, "POST", "/api/v2/events/fanout/", tenant.key, "mixed", body)
	if rec.Code != 202 {
		t.Fatalf("mixed hold %d %s", rec.Code, rec.Body.String())
	}
	var result struct{ Events []event }
	if err := json.Unmarshal(rec.Body.Bytes(), &result); err != nil || len(result.Events) != 2 {
		t.Fatalf("mixed receipt %+v %v", result, err)
	}
	var positions int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.polling_items WHERE project_id=$1", tenant.project).Scan(&positions); err != nil || positions != 0 {
		t.Fatalf("unfunded polling position %d %v", positions, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 2, 0)
	var holdID string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.credit_holds WHERE workspace_id=$1 AND state='held'", workspace).Scan(&holdID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=2 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	var funded bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&funded); err != nil || !funded {
		t.Fatalf("mixed funding failed %v %v", funded, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 2, 0, 1)
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.polling_items WHERE project_id=$1", tenant.project).Scan(&positions); err != nil || positions != 1 {
		t.Fatalf("funded polling publication %d %v", positions, err)
	}
}

func TestCreditHoldBatchCountsZeroRouteReceiptsAndFanoutCopies(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 2, tenant)
	store := postgresStore{pool}
	source := inboundSource{ID: tenant.endpoints[1], Project: tenant.project, Provider: "gocardless",
		Routes: []inboundRoute{{Pattern: "payments.confirmed", Destination: tenant.endpoints[0]}, {Pattern: "payments.confirmed", Destination: tenant.endpoints[1]}}}
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at)
		VALUES($1,clock_timestamp()+interval '1 hour') RETURNING activation_id::text`, tenant.project).Scan(&source.activation); err != nil {
		t.Fatal(err)
	}
	msgs, err := parseInboundBatch(source, []byte(`{"events":[{"id":"EV-hold-1","resource_type":"payments","action":"confirmed"},{"id":"EV-hold-2","resource_type":"payments","action":"failed"}]}`))
	if err != nil || len(msgs) != 2 || len(msgs[0].Destinations) != 2 || len(msgs[1].Destinations) != 0 {
		t.Fatalf("batch shape %+v %v", msgs, err)
	}
	if _, err = store.acceptInboundBatch(ctx, source, msgs); !errors.Is(err, errCreditHoldFull) {
		t.Fatalf("mixed batch undercounted capacity: %v", err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 0, 0)
	var receipts int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1", tenant.project).Scan(&receipts); err != nil || receipts != 0 {
		t.Fatalf("rejected batch recorded receipts %d %v", receipts, err)
	}
}

func TestCreditHoldAccountErasureAndFundingUseSameLockOrder(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 5, tenant)
	store := postgresStore{pool}
	events, _, err := store.accept(ctx, sha256.Sum256([]byte(tenant.key)), acceptance{
		AllowCreditHold: true, Deliveries: []delivery{{tenant.endpoints[0], "fixture.erasure", json.RawMessage(`{"id":"synthetic"}`)}}})
	if err != nil || len(events) != 1 {
		t.Fatalf("hold failed %v", err)
	}
	var holdID string
	if err := pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1", events[0].ID).Scan(&holdID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.credit_holds WHERE id=$1", holdID); err == nil {
		t.Fatal("active acknowledged hold was deleted")
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=1 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	erase, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer erase.Rollback(ctx)
	if _, err = erase.Exec(ctx, "UPDATE hookstride_data.projects SET active=false WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	reply := make(chan error, 1)
	go func() {
		var ok bool
		err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&ok)
		if err == nil && ok {
			err = fmt.Errorf("funded an erased project")
		}
		reply <- err
	}()
	time.Sleep(100 * time.Millisecond)
	// Erasure takes the project lock before deleting hold/receipt/event data.
	if _, err = erase.Exec(ctx, "DELETE FROM hookstride_data.events WHERE id=$1", events[0].ID); err != nil {
		t.Fatal(err)
	}
	if _, err = erase.Exec(ctx, "DELETE FROM hookstride_data.credit_holds WHERE id=$1", holdID); err != nil {
		t.Fatal(err)
	}
	if err = erase.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if err = <-reply; err != nil {
		t.Fatal(err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 0, 0)
}

func TestCreditHoldPausedDestinationDoesNotReserveUnrelatedFundedTraffic(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 0)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 5, tenant)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: store, reads: store}).routes()
	send := func(destination, key string) *httptest.ResponseRecorder {
		body := fmt.Sprintf(`{"endpoint":"%s","event_type":"hold.pause","payload":{}}`, destination)
		return creditRequest(h, "POST", "/api/v2/events/", tenant.key, key, body)
	}
	held := creditEvent(t, send(tenant.endpoints[0], "held-paused"), 202)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1 AND id=$2", tenant.project, tenant.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=1 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	funded := creditEvent(t, send(tenant.endpoints[1], "still-funded"), 201)
	if funded.Status != "pending" {
		t.Fatal("unrelated funded route was held")
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 1, 1)
	var holdID string
	if err := pool.QueryRow(ctx, "SELECT credit_hold_id::text FROM hookstride_data.events WHERE id=$1", held.ID).Scan(&holdID); err != nil {
		t.Fatal(err)
	}
	var ok bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&ok); err != nil || ok {
		t.Fatalf("paused destination released %v %v", ok, err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destinations SET active=true WHERE project_id=$1 AND id=$2", tenant.project, tenant.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_intake_grants SET allocated=2 WHERE workspace_id=$1", workspace); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.fund_credit_hold($1)", holdID).Scan(&ok); err != nil || !ok {
		t.Fatalf("resumed hold unavailable %v %v", ok, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 2, 0, 2)
}
