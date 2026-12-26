package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

func TestHistoricalJSONBTextBudgetMatchesPostgres(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	for _, sample := range []string{
		`null`, `true`, `false`, `"quote \" newline\n"`, `{}`, `[]`,
		`{"a":"😀","nested":[null,true,{"x":1.00,"large":1e100,"small":-2e-20}]}`,
		numericExpansionFixture(5),
	} {
		var size, actual int
		if err := pool.QueryRow(ctx, `SELECT
			hookstride_data.bounded_payload_text_size($1::jsonb,1048576),
			octet_length($1::jsonb::text)`, sample).Scan(&size, &actual); err != nil || size != actual {
			t.Fatalf("size=%d actual=%d err=%v", size, actual, err)
		}
		var denied *int
		if err := pool.QueryRow(ctx, "SELECT hookstride_data.bounded_payload_text_size($1::jsonb,$2)", sample, actual-1).Scan(&denied); err != nil || denied != nil {
			t.Fatalf("over exact budget: %v %v", denied, err)
		}
	}
	var denied *int
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.bounded_payload_text_size($1::jsonb,1048576)", numericExpansionFixture(9)).Scan(&denied); err != nil || denied != nil {
		t.Fatalf("historical oversized payload not gated: %v %v", denied, err)
	}
	deep := strings.Repeat("[", maxStoredPayloadDepth+1) + "0" + strings.Repeat("]", maxStoredPayloadDepth+1)
	if _, err := canonicalPayload(json.RawMessage(deep)); !errors.Is(err, errStoredPayloadBudget) {
		t.Fatalf("new input exceeded shared historical depth limit: %v", err)
	}
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.bounded_payload_text_size($1::jsonb,1048576)", deep).Scan(&denied); err != nil || denied != nil {
		t.Fatalf("historical deep payload not gated: %v %v", denied, err)
	}
}

func TestHistoricalOversizedPayloadScopesHistoryReplayAndDispatch(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner, foreign := seedTenant(t, ctx, pool, 10), seedTenant(t, ctx, pool, 10)
	// Simulate a real previously accepted event via the old direct storage
	// contract in the isolated database, not a fresh API admission.
	events, _, err := store.accept(ctx, sha256.Sum256([]byte(owner.key)), acceptance{
		Deliveries: []delivery{{owner.endpoints[0], "fixture.historical", json.RawMessage(numericExpansionFixture(9))}},
	})
	if err != nil || len(events) != 1 {
		t.Fatalf("history fixture: %v", err)
	}
	oldID := events[0].ID
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)", owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}

	handler := (api{publicV2API: true, publicProjectAPI: true, reads: store, writes: store}).routes()
	request := func(method, path, key, project string, want int) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(method, path, nil)
		r.Header.Set("Authorization", "Bearer "+key)
		r.Header.Set("X-Hookstride-Project", project)
		r.Header.Set("Idempotency-Key", "historical-replay")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("HTTP %d want %d: %.512s", w.Code, want, w.Body.String())
		}
		return w
	}
	checkUnavailable := func(data []byte) {
		t.Helper()
		var record map[string]json.RawMessage
		if err := json.Unmarshal(data, &record); err != nil || record["payload"] != nil ||
			string(record["payload_available"]) != "false" || string(record["payload_unavailable_reason"]) != `"stored_payload_budget"` {
			t.Fatalf("unsafe or ambiguous record: %.512s (%v)", data, err)
		}
	}
	checkUnavailable(request("GET", "/api/v2/events/"+oldID+"/", owner.key, owner.project, 200).Body.Bytes())
	request("GET", "/api/v2/events/"+oldID+"/", foreign.key, foreign.project, 404)
	checkUnavailable(request("GET", privateHistoryV2Base+"events/"+oldID+"/", token, owner.project, 200).Body.Bytes())
	list := request("GET", privateHistoryV2Base+"events/?preview=1", token, owner.project, 200)
	if !strings.Contains(list.Body.String(), oldID) || strings.Contains(list.Body.String(), "payload_preview") {
		t.Fatal("historical record metadata missing or unsafe preview exposed")
	}
	export := request("GET", "/api/v1/events/export/?export_type=json", token, owner.project, 200)
	var exported eventExport
	if err := json.Unmarshal(export.Body.Bytes(), &exported); err != nil || len(exported.Results) != 1 {
		t.Fatal("bad export", err)
	}
	checkUnavailable(exported.Results[0])
	var calls atomic.Int32
	var healthyID string
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "historical-fixture-secret", healthyID, owner.endpoints[0])
		calls.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{owner.project, owner.endpoints[0]}, url: receiver.URL, secret: []byte("historical-fixture-secret")}, client: receiver.Client()}
	runClaim(t, ctx, worker, true)
	var status, failure string
	var httpStatus *int
	var unchanged bool
	if err := pool.QueryRow(ctx, `SELECT e.status,a.failure_type,a.http_status,e.payload=$2::jsonb
	FROM hookstride_data.events e JOIN hookstride_data.delivery_attempts a ON a.event_id=e.id WHERE e.id=$1`, oldID, numericExpansionFixture(9)).Scan(&status, &failure, &httpStatus, &unchanged); err != nil ||
		status != "failed" || failure != "stored_payload_budget" || httpStatus != nil || !unchanged || calls.Load() != 0 {
		t.Fatalf("historical failure was not truthful or payload changed: %q %q %v %v (%v)", status, failure, httpStatus, unchanged, err)
	}
	request("POST", "/api/v2/events/"+oldID+"/replay/", owner.key, owner.project, 409)
	var used, receipts int
	if err := pool.QueryRow(ctx, `SELECT
	(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1),
	(SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1 AND idempotency_key='historical-replay')`, owner.project).Scan(&used, &receipts); err != nil || used != 1 || receipts != 0 {
		t.Fatalf("unsafe replay debit: %d %d %v", used, receipts, err)
	}
	healthyID = seedDelivery(t, ctx, store, owner)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, healthyID, 1, http.StatusNoContent, "delivered", "delivered")
	if calls.Load() != 1 {
		t.Fatal("healthy receiver was blocked by historical item")
	}
}

func TestHistoricalPayloadExportStopsAtExistingEncodedBudget(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 10)
	raw := numericExpansionFixture(2)
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
		SELECT $1::uuid,$2::uuid,'fixture.export',$3::jsonb FROM generate_series(1,10)`, owner.project, owner.endpoints[0], raw); err != nil {
		t.Fatal(err)
	}
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1,$2)", owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	exported, err := (postgresStore{pool}).exportEvents(ctx, digest, eventListOptions{}, true)
	if err != nil || !exported.Truncated || len(exported.Results) != 7 {
		t.Fatalf("bounded detailed export: count=%d truncated=%v err=%v", len(exported.Results), exported.Truncated, err)
	}
	var sum int
	for _, record := range exported.Results {
		var entry map[string]json.RawMessage
		if err := json.Unmarshal(record, &entry); err != nil || entry["payload"] == nil || entry["payload_available"] != nil {
			t.Fatalf("safe payload was not preserved: %v", err)
		}
		encoded, err := json.Marshal(record)
		if err != nil {
			t.Fatal(err)
		}
		sum += len(encoded)
	}
	if sum > maxExportRecordBytes {
		t.Fatalf("encoded export exceeded byte budget: %d", sum)
	}
}
