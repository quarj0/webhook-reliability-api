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
	receiverResponse := int64(230500)
	if ok, err := store.finishDelivery(ctx, *job, deliveryResult{
		status: &notFound, outcome: "failed", failureType: "receiver_http", receiverResponseUS: &receiverResponse,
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
		failedRows[0]["attempt_count"] != float64(1) || failedRows[0]["last_error"] != "receiver_http" ||
		failedRows[0]["last_http_status"] != float64(404) || failedRows[0]["last_receiver_response_ms"] != 230.5 {
		t.Fatalf("filtered failed delivery lost its recorded attempt: %+v", failedRows)
	}
	byHTTP := readPage(owner.key, eventsPath+"?q=404")
	if byHTTP.Count != 1 || decodeRows(byHTTP)[0]["id"] != source {
		t.Fatal("HTTP quick search omitted the actual retained attempt")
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
	for _, query := range []string{"status=ready", "endpoint=bad", "http_status=999", "to_date=wrong", "idempotency_key=" + strings.Repeat("x", 256)} {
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

func TestDashboardListPayloadProjectionPrivateBoundedAndScoped(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	small := seedDelivery(t, ctx, store, owner)
	large := seedDelivery(t, ctx, store, owner)
	expired := seedDelivery(t, ctx, store, owner)
	foreign := seedDelivery(t, ctx, store, other)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET payload=jsonb_build_object('secret','fixture','visible','receipt') WHERE id=$1::uuid`, small); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET payload=jsonb_build_object('large',repeat('x',5000)) WHERE id=$1::uuid`, large); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET status='held_for_credits',credit_hold_expires_at=statement_timestamp()-interval '1 second' WHERE id=$1::uuid`, expired); err != nil {
		t.Fatal(err)
	}
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	handler := api{reads: store, publicProjectAPI: true}.routes()
	req := func(key, project, path string, want int) map[string]map[string]any {
		t.Helper()
		r := httptest.NewRequest(http.MethodGet, path, nil)
		r.Header.Set("Authorization", "Bearer "+key)
		r.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("HTTP %d want %d (%s)", w.Code, want, w.Body.String())
		}
		if want != 200 {
			return nil
		}
		var page eventListPage
		if err := json.Unmarshal(w.Body.Bytes(), &page); err != nil {
			t.Fatal(err)
		}
		var rows []map[string]any
		if err := json.Unmarshal(page.Results, &rows); err != nil {
			t.Fatal(err)
		}
		result := map[string]map[string]any{}
		for _, row := range rows {
			result[row["id"].(string)] = row
		}
		return result
	}
	base := "/api/v1/events/"
	normal := req(owner.key, owner.project, base, 200)
	if _, ok := normal[small]["payload_preview"]; ok {
		t.Fatal("public event list included payload preview")
	}
	req(owner.key, owner.project, base+"?preview=1", 401)
	req(token, other.project, base+"?preview=1", 401)
	req(token, owner.project, "/go"+base+"?preview=1", 401)
	valid := req(token, owner.project, base+"?preview=1", 200)
	if valid[foreign] != nil {
		t.Fatal("foreign payload exposed")
	}
	if preview, ok := valid[small]["payload_preview"].(map[string]any); !ok || preview["visible"] != "receipt" {
		t.Fatal("private bounded preview missing")
	}
	for _, id := range []string{large, expired} {
		if _, ok := valid[id]["payload_preview"]; ok {
			t.Fatal("oversized or expired payload exposed")
		}
	}
}
