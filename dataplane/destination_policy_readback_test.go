package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestAppliedDispatchObservationScopeAndDebt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	epoch := dispatchFixtureAuthority(t, ctx, pool, tenant)
	destination := tenant.endpoints[0]
	token := "whdr_" + strings.Repeat("e", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	dispatchFixtureExec(t, ctx, pool, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", tenant.project, digest[:])
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery_policies
	  (project_id,destination_id,handoff_epoch,revision,mode,max_concurrency,requests,period_seconds,burst)
	  VALUES($1::uuid,$2::uuid,$3::uuid,1,'fixed',4,2,60,2)`, tenant.project, destination, epoch)
	h := api{reads: store, destinationHealthReader: store, destinationObservabilityReader: store}.routes()
	request := func(key, project, path string, wanted int, result any) {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, privateHistoryV2Base+path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		if w.Code != wanted || w.Header().Get(privateHistoryV2Marker) != "1" {
			t.Fatalf("health scoped response %d want %d: %s", w.Code, wanted, w.Body.String())
		}
		if wanted == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), result); err != nil {
				t.Fatal(err)
			}
		}
	}
	healthPath := "destinations/" + destination + "/health/"
	var snap destinationHealthSnapshot
	request(token, tenant.project, healthPath, 200, &snap)
	if snap.DispatchConcurrency != nil || snap.DispatchPolicyObservation != nil {
		t.Fatalf("configured policy falsely observed before worker state: %+v", snap)
	}
	for range 2 {
		seedDelivery(t, ctx, store, tenant)
		job := managedClaim(t, ctx, store, tenant)
		if job == nil {
			t.Fatal("managed claim missing")
		}
		decision, err := store.reserveManagedDispatch(ctx, tenant.project, *job)
		if err != nil || decision.circuit == nil {
			t.Fatalf("real permit not granted: %+v %v", decision, err)
		}
	}
	var cursor time.Time
	var rawCapacity int
	if err := pool.QueryRow(ctx, `SELECT next_send_at,concurrency FROM hookstride_data.destination_dispatch_limits WHERE project_id=$1::uuid`, tenant.project).Scan(&cursor, &rawCapacity); err != nil {
		t.Fatal(err)
	}
	if rawCapacity != 2 {
		t.Fatalf("fixture did not distinguish adaptive state from fixed cap: %d", rawCapacity)
	}
	request(token, tenant.project, healthPath, 200, &snap)
	policy := snap.DispatchPolicyObservation
	if snap.DispatchConcurrency == nil || *snap.DispatchConcurrency != 4 || policy == nil ||
		policy.Revision != 1 || policy.Mode != "fixed" || policy.ConfiguredCap != 4 || policy.ActivePermits != 2 ||
		policy.RateState != "blocked" || policy.RateEligibleAt == nil || !policy.RateEligibleAt.Equal(cursor.Add(-30*time.Second)) {
		t.Fatalf("wrong applied fixed cap or rate debt: %+v evidence %+v", snap, policy)
	}
	var many destinationObservabilitySnapshot
	batchPath := "destinations/observability/?destination=" + destination + "&recovery="
	request(token, tenant.project, batchPath+"1", 200, &many)
	if len(many.Results) != 1 || many.Results[0].Concurrency == nil || *many.Results[0].Concurrency != 4 ||
		many.Results[0].DispatchPolicyObservation == nil || many.Results[0].DispatchPolicyObservation.Revision != 1 {
		t.Fatalf("batch disagrees with health: %+v", many)
	}
	request(token, tenant.project, batchPath+"0", 200, &many)
	if len(many.Results) != 1 || many.Results[0].Concurrency != nil || many.Results[0].DispatchPolicyObservation != nil {
		t.Fatalf("unrequested recovery info exposed: %+v", many)
	}
	request(token, peer.project, healthPath, 401, nil)
	request(tenant.key, tenant.project, healthPath, 401, nil)
	request(token, tenant.project, "destinations/"+peer.endpoints[0]+"/health/", 404, nil)
	var cursorAfter time.Time
	var permits int
	if err := pool.QueryRow(ctx, `SELECT l.next_send_at,(SELECT count(*) FROM hookstride_data.destination_permits x WHERE x.project_id=l.project_id)
	  FROM hookstride_data.destination_dispatch_limits l WHERE project_id=$1::uuid`, tenant.project).Scan(&cursorAfter, &permits); err != nil || !cursorAfter.Equal(cursor) || permits != 2 {
		t.Fatalf("read changed durable permits or rate cursor: %v %d %v", cursorAfter, permits, err)
	}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destination_delivery_policies SET revision=2,max_concurrency=1 WHERE project_id=$1::uuid`, tenant.project)
	request(token, tenant.project, healthPath, 200, &snap)
	if snap.DispatchConcurrency != nil || snap.DispatchPolicyObservation != nil {
		t.Fatalf("stale revision misrepresented: %+v", snap)
	}
}

func TestRetryHistoryObservationUsesPersistedOutcomesAndHolds(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 1)
	peer := seedTenant(t, ctx, pool, 10)
	old := seedDelivery(t, ctx, store, peer)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 1, 4, tenant)
	epoch := dispatchFixtureAuthority(t, ctx, pool, tenant)
	var calls atomic.Int64
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		w.WriteHeader(http.StatusBadRequest)
	}))
	defer receiver.Close()
	hash := retryFixtureHash(receiver.URL)
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3 WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, tenant.endpoints[0], hash)
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery_policies
	  (project_id,destination_id,handoff_epoch,revision,retry_policy)
	  VALUES($1::uuid,$2::uuid,$3::uuid,1,$4::jsonb)`, tenant.project, tenant.endpoints[0], epoch, customRetryFixture)
	h := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	body := fmt.Sprintf(`{"endpoint":"%s","event_type":"fixture.retry.read","payload":{}}`, tenant.endpoints[0])
	funded := creditEvent(t, creditRequest(h, "POST", "/api/v2/events/", tenant.key, "funded", body), 201)
	held := creditEvent(t, creditRequest(h, "POST", "/api/v2/events/", tenant.key, "held", body), 202)
	expectCreditCounts(t, ctx, pool, workspace, 1, 1, 1)
	lookup := func(key, id string, wanted int) map[string]any {
		t.Helper()
		res := creditRequest(h, "GET", "/api/v2/events/"+id+"/", key, "", "")
		if res.Code != wanted {
			t.Fatalf("detail status %d want %d: %s", res.Code, wanted, res.Body.String())
		}
		var row map[string]any
		if wanted == 200 {
			if err := json.Unmarshal(res.Body.Bytes(), &row); err != nil {
				t.Fatal(err)
			}
			if strings.Contains(res.Body.String(), "retry_snapshot") || strings.Contains(res.Body.String(), "retry_receiver_sha256") {
				t.Fatal("private retry identity leaked")
			}
		}
		return row
	}
	check := func(row map[string]any, terminal, block any, revision any, queue bool) {
		t.Helper()
		if row["terminal_reason"] != terminal || row["dispatch_block_reason"] != block || row["retry_policy_revision"] != revision ||
			(row["queue_available_at"] != nil) != queue {
			t.Fatalf("incorrect retained evidence: %+v", row)
		}
	}
	check(lookup(tenant.key, held.ID, 200), nil, nil, nil, false)
	check(lookup(peer.key, old, 200), nil, nil, nil, true)
	lookup(peer.key, funded.ID, 404)
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{project: tenant.project}},
		resolveTarget: func(job deliveryJob) (deliveryTarget, error) {
			return deliveryTarget{scope: destinationScope{project: tenant.project, destination: job.destination}, url: receiver.URL, secret: []byte("disposable-fixture-only")}, nil
		}, client: receiver.Client(), managedDispatchPolicy: true}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3 WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, tenant.endpoints[0], retryFixtureHash(receiver.URL+"/different"))
	runClaim(t, ctx, worker, true)
	check(lookup(tenant.key, funded.ID, 200), nil, "receiver_identity_changed", float64(1), true)
	if calls.Load() != 0 {
		t.Fatal("blocked delivery sent to receiver")
	}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3 WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, tenant.endpoints[0], hash)
	makeDue(t, ctx, pool, funded.ID)
	runClaim(t, ctx, worker, true)
	check(lookup(tenant.key, funded.ID, 200), "permanent_receiver_response", nil, float64(1), false)
	if calls.Load() != 1 {
		t.Fatalf("expected one actual receiver response, got %d", calls.Load())
	}
	list := creditRequest(h, "GET", "/api/v2/events/", tenant.key, "", "")
	if list.Code != 200 {
		t.Fatalf("list status %d: %s", list.Code, list.Body.String())
	}
	var page struct {
		Results []map[string]any `json:"results"`
	}
	if err := json.Unmarshal(list.Body.Bytes(), &page); err != nil {
		t.Fatal(err)
	}
	if len(page.Results) != 2 {
		t.Fatalf("unexpected list scope: %+v", page.Results)
	}
	for _, row := range page.Results {
		if row["id"] == funded.ID {
			check(row, "permanent_receiver_response", nil, float64(1), false)
		} else if row["id"] == held.ID {
			check(row, nil, nil, nil, false)
		} else {
			t.Fatalf("unowned row %+v", row)
		}
	}
	expectCreditCounts(t, ctx, pool, workspace, 1, 1, 0)
}
