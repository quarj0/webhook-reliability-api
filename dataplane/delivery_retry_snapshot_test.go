package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

const customRetryFixture = `{"mode":"custom","delays_seconds":[2,3],"max_attempts":3,"max_age_seconds":60}`

func retryFixtureHash(url string) []byte {
	digest := sha256.Sum256([]byte("hookstride:retry-receiver:v1\x00" + url))
	return digest[:]
}

func TestFrozenRetryContractAndRetryAfter(t *testing.T) {
	zero := int64(0)
	raw := json.RawMessage(`{"version":1,"mode":"custom","delays_seconds":[2,3],"max_attempts":3,"max_age_seconds":60}`)
	policy, err := decodeFrozenDeliveryRetry(raw, &zero, make([]byte, 32))
	if err != nil {
		t.Fatal(err)
	}
	start := time.Unix(1000, 0)
	if why := policy.beforeRetry(1, start.Add(time.Hour), start); why != "" {
		t.Fatalf("never attempted event was rejected: %s", why)
	}
	if why := policy.beforeRetry(2, start.Add(time.Minute), start); why != "retry_age_exhausted" {
		t.Fatalf("age bound not enforced: %q", why)
	}
	if why := policy.beforeRetry(4, start, start); why != "retry_exhausted" {
		t.Fatalf("attempt bound not enforced: %q", why)
	}
	code := http.StatusServiceUnavailable
	retry := deliveryResult{status: &code}
	policy.classify(&retry, 1, start.Add(15*time.Second).UTC().Format(http.TimeFormat), start, start)
	if retry.outcome != "retry" || retry.retryDelay != 15*time.Second {
		t.Fatalf("absolute Retry-After shortened: %+v", retry)
	}
	age := deliveryResult{status: &code}
	policy.classify(&age, 2, "70", start, start)
	if age.outcome != "failed" || age.terminalReason != "retry_age_exhausted" || age.retryDelay != 0 {
		t.Fatalf("Retry-After shortened across hard cutoff: %+v", age)
	}
	for _, bad := range []string{
		`{"version":2,"mode":"standard"}`,
		`{"version":1,"mode":"extended","max_attempts":8}`,
		`{"version":1,"mode":"custom","delays_seconds":["1"],"max_attempts":2,"max_age_seconds":60}`,
		`{"version":1,"mode":"custom","delays_seconds":[5,4],"max_attempts":3,"max_age_seconds":60}`,
	} {
		if _, err := decodeFrozenDeliveryRetry(json.RawMessage(bad), &zero, make([]byte, 32)); err == nil {
			t.Fatalf("unsupported or malformed policy %s", bad)
		}
	}
}

func TestFrozenRetryAcceptedBeforeFundingAndManualReplayUsesCurrentPolicy(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 1, 4, tenant)
	epoch := dispatchFixtureAuthority(t, ctx, pool, tenant)
	hash := retryFixtureHash("https://receiver.example.invalid/immutable")
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3
		WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, tenant.endpoints[0], hash)
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery_policies
		(project_id,destination_id,handoff_epoch,revision,retry_policy)
		VALUES($1::uuid,$2::uuid,$3::uuid,1,$4::jsonb)`, tenant.project, tenant.endpoints[0], epoch, customRetryFixture)
	store := postgresStore{pool}
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	body := fmt.Sprintf(`{"endpoint":"%s","event_type":"fixture.retry","payload":{"value":1}}`, tenant.endpoints[0])
	funded := creditEvent(t, creditRequest(h, "POST", "/api/v2/events/", tenant.key, "funded", body), 201)
	held := creditEvent(t, creditRequest(h, "POST", "/api/v2/events/", tenant.key, "hold", body), 202)
	expectCreditCounts(t, ctx, pool, workspace, 1, 1, 1)
	assertSnapshot := func(id string, revision int, mode string) {
		t.Helper()
		var gotMode string
		var gotRevision int
		if err := pool.QueryRow(ctx, `SELECT retry_policy_revision,retry_snapshot->>'mode'
			FROM hookstride_data.events WHERE id=$1::uuid`, id).Scan(&gotRevision, &gotMode); err != nil ||
			gotRevision != revision || gotMode != mode {
			t.Fatalf("wrong durable retry snapshot for original event: %d %q %v", gotRevision, gotMode, err)
		}
	}
	assertSnapshot(funded.ID, 1, "custom")
	assertSnapshot(held.ID, 1, "custom")
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destination_delivery_policies
		SET retry_policy='{"mode":"extended"}',revision=2 WHERE project_id=$1::uuid`, tenant.project)
	duplicate := creditEvent(t, creditRequest(h, "POST", "/api/v2/events/", tenant.key, "hold", body), 200)
	if duplicate.ID != held.ID || duplicate.Status != heldCreditStatus {
		t.Fatalf("retry acceptance changed held identity: %+v", duplicate)
	}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.workspace_intake_grants SET allocated=3 WHERE workspace_id=$1::uuid`, workspace)
	var released bool
	if err := pool.QueryRow(ctx, `SELECT hookstride_data.fund_credit_hold(credit_hold_id)
		FROM hookstride_data.events WHERE id=$1::uuid`, held.ID).Scan(&released); err != nil || !released {
		t.Fatalf("could not release disposable hold: %t %v", released, err)
	}
	expectCreditCounts(t, ctx, pool, workspace, 2, 0, 2)
	assertSnapshot(held.ID, 1, "custom")
	dispatchFixtureExec(t, ctx, pool, `DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid`, funded.ID)
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.events SET status='failed' WHERE id=$1::uuid`, funded.ID)
	replayed := creditEvent(t, creditRequest(h, "POST", "/api/v2/events/"+funded.ID+"/replay/", tenant.key, "manual", ""), 201)
	assertSnapshot(replayed.ID, 2, "extended")
	if replayed.ID == funded.ID || replayed.ReplayedFrom == nil || *replayed.ReplayedFrom != funded.ID {
		t.Fatalf("new manual replay lineage missing: %+v", replayed)
	}
	expectCreditCounts(t, ctx, pool, workspace, 3, 0, 2)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET retry_policy_revision=5 WHERE id=$1::uuid`, funded.ID); !claimAuthoritySQLState(err, "55000") {
		t.Fatalf("accepted revision was mutable: %v", err)
	}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.events SET status='pending' WHERE id=$1::uuid`, funded.ID)
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
		VALUES($1::uuid,$2::uuid,$3::uuid)`, funded.ID, tenant.project, tenant.endpoints[0])
	assertSnapshot(funded.ID, 1, "custom") // same-ID recovery cannot adopt the latest policy.
	if _, err := store.claimDelivery(ctx, destinationScope{project: tenant.project}, deliveryLease); !claimAuthoritySQLState(err, "55000") {
		t.Fatalf("old worker claimed frozen accepted policy: %v", err)
	}
}

func TestFrozenRetrySignedReceiverChangeAndExpiryMakeNoAttempt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 12)
	epoch := dispatchFixtureAuthority(t, ctx, pool, tenant)
	var sends atomic.Int64
	var eventID string
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.URL.Path != "/original" || req.Header.Get("X-Webhook-Id") != eventID ||
			req.Header.Get("X-Webhook-Signature") == "" || req.Header.Get("X-Webhook-Destination") != tenant.endpoints[0] {
			t.Error("incorrect signed receiver or event identity")
		}
		sends.Add(1)
		w.Header().Set("Retry-After", "9")
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer receiver.Close()
	orig := receiver.URL + "/original"
	hash := retryFixtureHash(orig)
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3
		WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, tenant.endpoints[0], hash)
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery_policies
		(project_id,destination_id,handoff_epoch,revision,retry_policy)
		VALUES($1::uuid,$2::uuid,$3::uuid,1,$4::jsonb)`, tenant.project, tenant.endpoints[0], epoch, customRetryFixture)
	store := postgresStore{pool}
	eventID = seedDelivery(t, ctx, store, tenant)
	target := func(job deliveryJob) (deliveryTarget, error) {
		return deliveryTarget{scope: destinationScope{project: tenant.project, destination: job.destination},
			url: orig, secret: []byte("retry-signature-local-fixture")}, nil
	}
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{project: tenant.project}},
		resolveTarget: target, client: receiver.Client(), managedDispatchPolicy: true}
	setHash := func(value []byte) {
		dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3
			WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, tenant.endpoints[0], value)
	}
	setHash(retryFixtureHash(receiver.URL + "/different"))
	runClaim(t, ctx, worker, true)
	var blocked string
	if err := pool.QueryRow(ctx, `SELECT dispatch_block_reason FROM hookstride_data.events WHERE id=$1::uuid`,
		eventID).Scan(&blocked); err != nil || blocked != "receiver_identity_changed" || sends.Load() != 0 {
		t.Fatalf("changed destination was contacted or falsely classified: %q %v %d", blocked, err, sends.Load())
	}
	setHash(hash)
	makeDue(t, ctx, pool, eventID)
	runClaim(t, ctx, worker, true)
	var until float64
	if err := pool.QueryRow(ctx, `SELECT EXTRACT(epoch FROM (available_at-clock_timestamp()))::float8
		FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid`, eventID).Scan(&until); err != nil ||
		until < 8 || sends.Load() != 1 {
		t.Fatalf("actual Retry-After was shortened: %.3f %d %v", until, sends.Load(), err)
	}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destination_delivery_policies
		SET retry_policy='{"mode":"extended"}',revision=2 WHERE project_id=$1::uuid`, tenant.project)
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.events SET created_at=clock_timestamp()-interval '65 seconds'
		WHERE id=$1::uuid`, eventID)
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destination_dispatch_limits SET blocked_until=NULL
		WHERE project_id=$1::uuid`, tenant.project)
	makeDue(t, ctx, pool, eventID)
	runClaim(t, ctx, worker, true)
	var status, reason string
	var attempts, metered int
	if err := pool.QueryRow(ctx, `SELECT status,terminal_reason,
		  (SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=e.id),
		  (SELECT sum(accepted)::int FROM hookstride_data.monthly_usage WHERE project_id=e.project_id)
		FROM hookstride_data.events e WHERE e.id=$1::uuid`, eventID).Scan(&status, &reason, &attempts, &metered); err != nil ||
		status != "failed" || reason != "retry_age_exhausted" || attempts != 1 || sends.Load() != 1 || metered != 1 {
		t.Fatalf("aged retry created false evidence or charge: %s %s %d %d %d %v", status, reason, attempts, metered, sends.Load(), err)
	}
}
