package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// The loopback-only fixture is disposable; never open the deployment fence.
func TestRestrictedKeyHTTPBoundaries(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	other := seedTenant(t, ctx, pool, 100)
	if _, err := pool.Exec(ctx, `
		ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT go_api_key_event_scopes_only;
		ALTER TABLE hookstride_data.api_keys DROP CONSTRAINT go_api_key_project_scopes_v2
	`); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		cleanup, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if _, err := pool.Exec(cleanup, `
			DELETE FROM hookstride_data.api_keys WHERE scopes IS NOT NULL;
			ALTER TABLE hookstride_data.api_keys ADD CONSTRAINT go_api_key_event_scopes_only
			 CHECK (
               scopes IS NULL OR scopes IN (
                   ARRAY['events:read']::text[],
                   ARRAY['events:replay']::text[],
                   ARRAY['events:write']::text[],
                   ARRAY['metrics:read']::text[],
                   ARRAY['events:read','events:replay']::text[],
                   ARRAY['events:read','events:write']::text[],
                   ARRAY['events:read','metrics:read']::text[],
                   ARRAY['events:replay','events:write']::text[],
                   ARRAY['events:replay','metrics:read']::text[],
                   ARRAY['events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write']::text[],
                   ARRAY['events:read','events:replay','metrics:read']::text[],
                   ARRAY['events:read','events:write','metrics:read']::text[],
                   ARRAY['events:replay','events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write','metrics:read']::text[]
               )
            );
			ALTER TABLE hookstride_data.api_keys ADD CONSTRAINT go_api_key_project_scopes_v2 CHECK (
               scopes IS NULL OR scopes IN (
                   ARRAY['events:read']::text[],
                   ARRAY['events:replay']::text[],
                   ARRAY['events:write']::text[],
                   ARRAY['metrics:read']::text[],
                   ARRAY['events:read','events:replay']::text[],
                   ARRAY['events:read','events:write']::text[],
                   ARRAY['events:read','metrics:read']::text[],
                   ARRAY['events:replay','events:write']::text[],
                   ARRAY['events:replay','metrics:read']::text[],
                   ARRAY['events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write']::text[],
                   ARRAY['events:read','events:replay','metrics:read']::text[],
                   ARRAY['events:read','events:write','metrics:read']::text[],
                   ARRAY['events:replay','events:write','metrics:read']::text[],
                   ARRAY['events:read','events:replay','events:write','metrics:read']::text[]
               )
            )
		`); err != nil {
			t.Errorf("restore disposable key fence: %v", err)
		}
	})
	issue := func(scope string) string {
		t.Helper()
		token := "whrk_fixture_" + tenant.project + "_" + scope
		digest := sha256.Sum256([]byte(token))
		if _, err := pool.Exec(ctx, `
			INSERT INTO hookstride_data.api_keys(digest, project_id, scopes)
			VALUES ($1, $2::uuid, $3::text[])
		`, digest[:], tenant.project, []string{scope}); err != nil {
			t.Fatal(err)
		}
		return token
	}
	writer, reader, replayer, metrics := issue("events:write"), issue("events:read"),
		issue("events:replay"), issue("metrics:read")
	bulkReplayer := issue(admissionBulkReplayScope)
	exporter := issue("events:export")
	destinationTester := issue(admissionDestinationTestScope)
	store := postgresStore{db: pool}
	firstGate, secondGate := newRuntimeAdmission(store, false), newRuntimeAdmission(store, false)
	rateCalls := map[string]int{}
	rate := func(_ context.Context, project string) (bool, error) {
		rateCalls[project]++
		return true, nil
	}
	firstGate.rate, secondGate.rate = rate, rate
	first := api{writes: newGroupedIntake(store), reads: store, admission: firstGate, publicV2API: true}.routes()
	second := api{writes: newGroupedIntake(store), reads: store, admission: secondGate, publicV2API: true}.routes()
	request := func(handler http.Handler, method, path, token, idem, body string, want int) []byte {
		t.Helper()
		req := httptest.NewRequest(method, "/api/v2/"+path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("Idempotency-Key", idem)
		req.Header.Set("Content-Type", "application/json")
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		if res.Code != want {
			t.Fatalf("%s %s status=%d want=%d: %s", method, path, res.Code, want, res.Body)
		}
		return res.Body.Bytes()
	}
	payload := fmt.Sprintf(`{"endpoint":%q,"event_type":"scope.test","payload":{"private":"fixture-marker"}}`, tenant.endpoints[0])
	created := request(first, "POST", "events/", writer, "one", payload, 201)
	var result struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(created, &result); err != nil || result.ID == "" {
		t.Fatalf("invalid acceptance: %v", err)
	}
	duplicate := request(second, "POST", "events/", writer, "one", payload, 200)
	var receipt struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(duplicate, &receipt); err != nil || receipt.ID != result.ID ||
		strings.Contains(string(duplicate), "fixture-marker") {
		t.Fatalf("duplicate must preserve ID without history disclosure: %s", duplicate)
	}
	path := "events/" + result.ID + "/"
	request(first, "GET", path, writer, "", "", 404)
	request(second, "GET", "events/", writer, "", "", 401)
	request(first, "GET", path, reader, "", "", 200)
	request(second, "GET", path, other.key, "", "", 404)
	before := rateCalls[tenant.project]
	request(first, "POST", "events/", reader, "denied", payload, 401)
	request(second, "POST", path+"replay/", writer, "denied", "", 401)
	request(first, "POST", "events/", replayer, "denied", payload, 401)
	request(second, "POST", "events/bulk-replay/", metrics, "denied", "{}", 401)
	bulk := fmt.Sprintf(`{"event_ids":[%q]}`, result.ID)
	request(first, "POST", "events/bulk-replay/", replayer, "single-only", bulk, 401)
	if rateCalls[tenant.project] != before || rateCalls[other.project] != 0 {
		t.Fatalf("denied scope consumed project admission budget: %v", rateCalls)
	}
	// Valid identity plus write scope still cannot target another project's row.
	foreignPayload := fmt.Sprintf(`{"endpoint":%q,"event_type":"scope.test","payload":{}}`, other.endpoints[0])
	request(first, "POST", "events/", writer, "foreign-destination", foreignPayload, 400)
	if rateCalls[other.project] != 0 {
		t.Fatal("foreign project admission budget was charged")
	}
	var foreignEvents int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid", other.project).Scan(&foreignEvents); err != nil || foreignEvents != 0 {
		t.Fatalf("foreign project mutated: events=%d err=%v", foreignEvents, err)
	}
	request(first, "GET", "stats/", reader, "", "", 401)
	request(second, "GET", "stats/", metrics, "", "", 200)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.events SET status='failed' WHERE id=$1::uuid", result.ID); err != nil {
		t.Fatal(err)
	}
	replayed := request(first, "POST", path+"replay/", replayer, "replay", "", 201)
	if strings.Contains(string(replayed), "fixture-marker") {
		t.Fatal("replay-only key received original payload")
	}
	request(second, "POST", path+"replay/", replayer, "replay", "", 200)
	request(first, "POST", path+"replay/", bulkReplayer, "bulk-only", "", 401)
	bulkAccepted := request(second, "POST", "events/bulk-replay/", bulkReplayer, "bulk-accepted", bulk, 200)
	var completed struct {
		Results []bulkReplayItem `json:"results"`
	}
	if err := json.Unmarshal(bulkAccepted, &completed); err != nil || len(completed.Results) != 1 ||
		completed.Results[0].Status != http.StatusCreated || completed.Results[0].EventID == "" {
		t.Fatalf("standalone bulk grant did not replay eligible project event: %s", bulkAccepted)
	}
	foreignEvent := seedDelivery(t, ctx, store, other)
	foreignBulk := fmt.Sprintf(`{"event_ids":[%q]}`, foreignEvent)
	rejected := request(second, "POST", "events/bulk-replay/", bulkReplayer, "other-project", foreignBulk, 200)
	completed.Results = nil
	if err := json.Unmarshal(rejected, &completed); err != nil || len(completed.Results) != 1 ||
		completed.Results[0].Status != http.StatusNotFound || completed.Results[0].EventID != "" {
		t.Fatalf("bulk replay must be isolated to the credential's project: %s", rejected)
	}
	exportPath := "events/export/?export_type=json"
	request(first, "GET", exportPath, reader, "", "", 401)
	request(first, "GET", exportPath, tenant.key, "", "", 401)
	request(first, "HEAD", exportPath, exporter, "", "", 405)
	request(first, "POST", exportPath, exporter, "not-get", "", 405)
	request(first, "GET", "events/", exporter, "", "", 401)
	exported := request(first, "GET", exportPath+"&q="+result.ID, exporter, "", "", 200)
	if !strings.Contains(string(exported), "fixture-marker") {
		t.Fatalf("explicit export grant did not include the permitted record: %s", exported)
	}
	emptyExport := request(first, "GET", exportPath+"&q="+foreignEvent, exporter, "", "", 200)
	if strings.Contains(string(emptyExport), foreignEvent) {
		t.Fatalf("foreign event appeared in export: %s", emptyExport)
	}
	testDestination := "destinations/" + tenant.endpoints[0] + "/test/"
	request(first, "POST", testDestination, writer, "test-not-write", "", 401)
	request(first, "POST", testDestination, tenant.key, "test-not-legacy", "", 401)
	request(first, "POST", "events/", destinationTester, "no-general-intake", payload, 401)
	request(first, "POST", testDestination, destinationTester, "no-custom-body", "{}", 400)
	request(first, "POST", "destinations/"+other.endpoints[0]+"/test/", destinationTester, "other-test", "", 400)
	testResult := request(first, "POST", testDestination, destinationTester, "own-test", "", 202)
	testRetry := request(second, "POST", testDestination, destinationTester, "own-test", "", 202)
	if string(testResult) != string(testRetry) || !strings.Contains(string(testResult), "\"id\"") {
		t.Fatalf("scoped destination test must return the same receipt on retry: %s, %s", testResult, testRetry)
	}
	digest := sha256.Sum256([]byte(writer))
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.api_keys SET revoked_at=now() WHERE digest=$1", digest[:]); err != nil {
		t.Fatal(err)
	}
	request(first, "POST", "events/", writer, "one", payload, 401)
	request(second, "POST", "events/", writer, "two", payload, 401)
}
