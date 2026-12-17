package main

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"slices"
	"strings"
	"testing"
)

func TestEventListScopesFiltersAndPaginatesDeliveryHistory(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	source := seedDelivery(t, ctx, store, owner)
	seedDelivery(t, ctx, store, other)

	scope := destinationScope{owner.project, owner.endpoints[0]}
	job, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil || job.id != source {
		t.Fatalf("could not claim source: %v", err)
	}
	notFound := 404
	if ok, err := store.finishDelivery(ctx, *job, deliveryResult{
		status: &notFound, outcome: "failed", failureType: "receiver_http",
	}); err != nil || !ok {
		t.Fatalf("could not record failed delivery: %v", err)
	}
	replayed, _, err := store.accept(ctx, sha256.Sum256([]byte(owner.key)), acceptance{
		ReplayedFrom: source,
		Key:          "replay-key",
		Scope:        "replay:" + source,
	})
	if err != nil || len(replayed) != 1 {
		t.Fatalf("could not seed owner replay: %v", err)
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.events SET created_at = '2022-02-03 23:59:59+00'
		WHERE project_id = $1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}

	handler := api{reads: store, publicProjectAPI: true}.routes()
	request := func(key, path string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		recorder := httptest.NewRecorder()
		handler.ServeHTTP(recorder, req)
		return recorder
	}
	readPage := func(key, path string) eventListPage {
		t.Helper()
		response := request(key, path)
		var page eventListPage
		if response.Code != 200 || json.Unmarshal(response.Body.Bytes(), &page) != nil {
			t.Fatalf("list returned %d: %s", response.Code, response.Body)
		}
		return page
	}
	decodeRows := func(page eventListPage) []map[string]any {
		t.Helper()
		var rows []map[string]any
		if err := json.Unmarshal(page.Results, &rows); err != nil {
			t.Fatal(err)
		}
		for _, row := range rows {
			if _, hasPayload := row["payload"]; hasPayload {
				t.Fatal("event list returned the payload")
			}
			if _, hasAttempts := row["attempts"]; hasAttempts {
				t.Fatal("event list returned attempt details")
			}
		}
		return rows
	}

	const eventsPath = "/api/v1/events/"
	page1 := readPage(owner.key, eventsPath+"?limit=1&event_type=booking.confirmed")
	if page1.Count != 2 || page1.Next == nil || page1.Previous != nil {
		t.Fatalf("unexpected first page: %+v", page1)
	}
	page2 := readPage(owner.key, *page1.Next)
	if page2.Count != 2 || page2.Previous == nil || page2.Next != nil {
		t.Fatalf("unexpected second page: %+v", page2)
	}
	rows1, rows2 := decodeRows(page1), decodeRows(page2)
	if len(rows1) != 1 || len(rows2) != 1 {
		t.Fatalf("limit returned %d and %d results", len(rows1), len(rows2))
	}
	ordered := []string{replayed[0].ID, source}
	slices.Sort(ordered)
	if rows1[0]["id"] != ordered[1] || rows2[0]["id"] != ordered[0] {
		t.Fatal("events with the same timestamp were not paginated in stable order")
	}
	if first := readPage(owner.key, *page2.Previous); string(first.Results) != string(page1.Results) {
		t.Fatal("previous link lost the original pagination filters")
	}
	public := readPage(owner.key, "/go"+eventsPath+"?limit=1&event_type=booking.confirmed")
	if public.Next == nil || !strings.HasPrefix(*public.Next, "/go"+eventsPath+"?") ||
		string(public.Results) != string(page1.Results) {
		t.Fatalf("public list lost scope or its Go base URL: %+v", public)
	}

	failed := readPage(owner.key, eventsPath+"?status=failed&http_status=404&from_date=2022-02-03&to_date=2022-02-03")
	failedRows := decodeRows(failed)
	if failed.Count != 1 || len(failedRows) != 1 || failedRows[0]["id"] != source ||
		failedRows[0]["attempt_count"] != float64(1) || failedRows[0]["last_error"] != "receiver_http" {
		t.Fatalf("filtered failed delivery lost its recorded attempt: %+v", failedRows)
	}
	replayPage := readPage(owner.key, eventsPath+"?origin=replay&q=BOOKING&endpoint="+owner.endpoints[0])
	replayRows := decodeRows(replayPage)
	if replayPage.Count != 1 || len(replayRows) != 1 || replayRows[0]["replayed_from"] != source ||
		replayRows[0]["idempotency_key"] != "replay-key" {
		t.Fatalf("filtered replay history lost its lineage: %+v", replayRows)
	}
	for _, query := range []string{"q=replay-key", "idempotency_key=replay-key"} {
		found := readPage(owner.key, eventsPath+"?"+query)
		foundRows := decodeRows(found)
		if found.Count != 1 || len(foundRows) != 1 || foundRows[0]["id"] != replayed[0].ID {
			t.Fatalf("correlation filter %q failed: %+v", query, foundRows)
		}
	}
	if found := readPage(owner.key, eventsPath+"?q="+owner.endpoints[0]); found.Count != 2 {
		t.Fatalf("destination UUID filter failed: %+v", found)
	}
	for _, page := range []eventListPage{
		readPage(other.key, eventsPath+"?idempotency_key=replay-key"),
		readPage(other.key, eventsPath+"?q="+owner.endpoints[0]),
		readPage(owner.key, eventsPath+"?idempotency_key=REPLAY-KEY"),
		readPage(other.key, eventsPath+"?q="+source),
		readPage(owner.key, eventsPath+"?to_date=2022-02-02"),
	} {
		if page.Count != 0 || string(page.Results) != "[]" {
			t.Fatalf("empty or out-of-scope result leaked history: %+v", page)
		}
	}
	if response := request("whrk_invalid", eventsPath); response.Code != 401 {
		t.Fatalf("invalid bearer token returned %d", response.Code)
	}
	for _, query := range []string{"status=ready", "endpoint=bad", "http_status=999", "to_date=wrong", "idempotency_key="+strings.Repeat("x", 256)} {
		if response := request(owner.key, eventsPath+"?"+query); response.Code != 400 {
			t.Fatalf("invalid filter %q returned %d", query, response.Code)
		}
	}

	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.projects SET config_expires_at = now() - interval '1 second'
		WHERE id = $1::uuid`, owner.project); err != nil {
		t.Fatal(err)
	}
	if response := request(owner.key, eventsPath); response.Code != 401 {
		t.Fatalf("expired project configuration returned %d", response.Code)
	}
}

func TestEventListBoundsPagination(t *testing.T) {
	options, invalid := parseEventList(url.Values{"limit": {"500"}, "offset": {"-4"}})
	if invalid != nil || options.limit != 200 || options.offset != 0 {
		t.Fatalf("unexpected pagination bounds: %+v, %v", options, invalid)
	}
}

func TestLatestHTTPStatusFilter(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	success := seedDelivery(t, ctx, store, owner)
	throttled := seedDelivery(t, ctx, store, owner)
	failed := seedDelivery(t, ctx, store, owner)
	networkError := seedDelivery(t, ctx, store, owner)
	untouched := seedDelivery(t, ctx, store, owner)
	foreign := seedDelivery(t, ctx, store, other)
	// The latest attempt is identified by attempt number, not the maximum
	// response code nor any previous match. A null latest status stays null.
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.delivery_attempts
		(event_id, attempt_number, http_status, outcome, event_age_ms, internal_pre_dispatch_us)
		VALUES
		($1::uuid, 1, 503, 'retry', 0, 0),
		($1::uuid, 2, 204, 'delivered', 0, 0),
		($2::uuid, 1, 429, 'retry', 0, 0),
		($3::uuid, 1, 599, 'failed', 0, 0),
		($4::uuid, 1, 200, 'retry', 0, 0),
		($4::uuid, 2, NULL, 'retry', 0, 0),
		($5::uuid, 1, 503, 'failed', 0, 0)`,
		success, throttled, failed, networkError, foreign); err != nil {
		t.Fatal(err)
	}
	handler := api{reads: store, publicProjectAPI: true}.routes()
	const path = "/api/v1/events/"
	request := func(key, query string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet, path+query, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, req)
		return response
	}
	type item struct {
		ID   string `json:"id"`
		Code *int   `json:"latest_http_status"`
	}
	read := func(query string, count int64, echo string) []item {
		t.Helper()
		response := request(owner.key, query)
		var page eventListPage
		var rows []item
		if response.Code != 200 || json.Unmarshal(response.Body.Bytes(), &page) != nil ||
			json.Unmarshal(page.Results, &rows) != nil || page.Count != count ||
			response.Header().Get("X-Hookstride-Latest-HTTP-Status-Filter") != echo {
			t.Fatalf("filter %q returned %d: %s", query, response.Code, response.Body)
		}
		return rows
	}
	for _, tc := range []struct {
		filter, id string
		code       int
	}{
		{"2xx", success, 204}, {"429", throttled, 429}, {"5xx", failed, 599},
	} {
		rows := read("?latest_http_status="+tc.filter, 1, tc.filter)
		if len(rows) != 1 || rows[0].ID != tc.id || rows[0].Code == nil || *rows[0].Code != tc.code {
			t.Fatalf("latest filter %q returned %+v", tc.filter, rows)
		}
	}
	// Historical exact matches retain their existing semantics.
	rows := read("?http_status=503", 1, "")
	if len(rows) != 1 || rows[0].ID != success {
		t.Fatalf("historical filter changed: %+v", rows)
	}
	if rows := read("?latest_http_status=5xx&endpoint="+other.endpoints[0], 0, "5xx"); len(rows) != 0 {
		t.Fatalf("foreign endpoint leaked: %+v", rows)
	}
	rows = read("", 5, "")
	for _, row := range rows {
		if (row.ID == networkError || row.ID == untouched) && row.Code != nil {
			t.Fatalf("event without latest HTTP response fabricated a status: %+v", row)
		}
	}
	// Both export representations use the same scoped list query. Private
	// dashboard credentials remain distinct from public project keys.
	token := "whdr_" + strings.Repeat("cd", 32)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys (project_id, digest)
		VALUES ($1::uuid, $2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	exportHandler := api{reads: store}.routes()
	for _, format := range []string{"csv", "json"} {
		req := httptest.NewRequest(http.MethodGet, "/api/v1/events/export/?export_type="+format+"&latest_http_status=5xx", nil)
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("X-Hookstride-Project", owner.project)
		response := httptest.NewRecorder()
		exportHandler.ServeHTTP(response, req)
		var result eventExport
		if response.Code != 200 || response.Header().Get("X-Hookstride-Latest-HTTP-Status-Filter") != "5xx" ||
			json.Unmarshal(response.Body.Bytes(), &result) != nil || len(result.Results) != 1 || result.Truncated {
			t.Fatalf("filtered export %s returned %d: %s", format, response.Code, response.Body)
		}
		var row item
		if json.Unmarshal(result.Results[0], &row) != nil || row.ID != failed {
			t.Fatalf("filtered export %s returned incorrect event: %s", format, result.Results[0])
		}
	}
	for _, query := range []string{"?latest_http_status=0xx", "?latest_http_status=600",
		"?latest_http_status=5XX", "?latest_http_status=2xx&latest_http_status=5xx"} {
		if response := request(owner.key, query); response.Code != 400 {
			t.Fatalf("invalid latest filter %q returned %d", query, response.Code)
		}
	}
}

func TestParseLatestHTTPStatus(t *testing.T) {
	for raw, bounds := range map[string][2]int{"1xx": {100, 199}, "2xx": {200, 299}, "429": {429, 429}, "5xx": {500, 599}} {
		options, invalid := parseEventList(url.Values{"latest_http_status": {raw}})
		if invalid != nil || options.latestHTTPMin != bounds[0] || options.latestHTTPMax != bounds[1] || options.latestHTTPFilter != raw {
			t.Fatalf("invalid latest status bounds for %q: %+v %v", raw, options, invalid)
		}
	}
}
