package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type evidenceFailingReader struct{}

func (evidenceFailingReader) Read(p []byte) (int, error) {
	return copy(p, []byte(`{"status":"ok"}`)), io.ErrUnexpectedEOF
}

func TestDeliveryResponseEvidenceBoundsAndRedacts(t *testing.T) {
	for _, fixture := range []struct {
		name, contentType, contentEncoding, body, state string
		want                                            map[string]any
	}{
		{"json", "application/problem+json", "", `{"status":"failed","code":429,"retryable":true,"message":"private-key-fixture","token":"secret","api_key":"secret","nested":{"x":4}}`, "redacted_json", map[string]any{"status": "failed", "code": 429, "retryable": true, "message": "[REDACTED]"}},
		{"exact-numeric", "application/json", "", `{"code":200.0000000000000001,"status":999,"error_code":200,"error":{"nested":"secret"}}`, "redacted_json", map[string]any{"code": "[REDACTED]", "status": "[REDACTED]", "error_code": 200, "error": "[REDACTED]"}},
		{"duplicate", "application/json", "", `{"code":200,"code":500}`, "invalid_json", nil},
		{"trailing", "application/json", "", `{"status":"ok"} {"message":"error"}`, "invalid_json", nil},
		{"array", "application/json", "", `["ok","secret"]`, "unsupported_content", nil},
		{"unknown-keys", "application/json", "", `{"secret":"signed-token","private-id":"ok"}`, "redacted", nil},
		{"empty", "", "", "", "empty", nil},
		{"text", "text/plain; charset=utf-8", "", "OK\n", "safe_text", map[string]any{"message": "ok"}},
		{"text-private", "text/plain", "", "private body", "redacted", nil},
		{"binary", "application/octet-stream", "", "foo", "unsupported_content", nil},
		{"encoded", "application/json", "gzip", `{"status":"ok"}`, "unsupported_content", nil},
		{"budget", "application/json", "", strings.Repeat("x", responseEvidenceBytes+13), "over_budget", nil},
		{"at-budget", "application/json", "", strings.Repeat("x", responseEvidenceBytes), "over_budget", nil},
	} {
		t.Run(fixture.name, func(t *testing.T) {
			reader := strings.NewReader(fixture.body)
			response := &http.Response{StatusCode: 200, Body: io.NopCloser(reader), Header: http.Header{
				"Content-Type": {fixture.contentType}, "Content-Encoding": {fixture.contentEncoding},
			}}
			body, state := readDeliveryResponseEvidence(response)
			if state != fixture.state || !reflect.DeepEqual(body, fixture.want) {
				t.Fatalf("wrong safe diagnostic state=%q excerpt=%v", state, body)
			}
			consumed := len(fixture.body) - reader.Len()
			if consumed != min(responseEvidenceBytes, len(fixture.body)) {
				t.Fatalf("consumed %d response bytes", consumed)
			}
		})
	}
	response := &http.Response{StatusCode: 200, Body: io.NopCloser(evidenceFailingReader{}), Header: http.Header{"Content-Type": {"application/json"}}}
	if body, state := readDeliveryResponseEvidence(response); body != nil || state != "unreadable" {
		t.Fatalf("partial failed stream captured: %v %s", body, state)
	}
	reader := strings.NewReader("ok")
	response = &http.Response{StatusCode: 799, Body: io.NopCloser(reader), Header: http.Header{"Content-Type": {"text/plain"}}}
	if body, state := readDeliveryResponseEvidence(response); body != nil || state != "" || reader.Len() != 0 {
		t.Fatalf("nonstandard status should keep prior drain without inventing evidence: %v %s", body, state)
	}
}

func TestDeliveryResponseEvidenceCanonicalV2SignedTLS(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	dashboard := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(dashboard + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1::uuid,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	apiServer := httptest.NewTLSServer(api{
		writes: store, reads: store, metrics: newCachedDeliveryMetrics(store), throughputReader: store, publicV2API: true,
	}.routes())
	defer apiServer.Close()
	submit := func(key, idem string, destination string) string {
		t.Helper()
		raw, err := json.Marshal(delivery{destination, "booking.confirmed", json.RawMessage(`{"sequence":1}`)})
		if err != nil {
			t.Fatal(err)
		}
		code, body, err := call(apiServer.Client(), apiServer.URL, http.MethodPost, "/api/v2/events/", key, idem, raw)
		var accepted newEventRecord
		if err != nil || code != 201 || json.Unmarshal(body, &accepted) != nil || accepted.ID == "" {
			t.Fatalf("actual signed TLS intake: %d %v %s", code, err, body)
		}
		return accepted.ID
	}
	id := submit(owner.key, "receiver-response-fixture", owner.endpoints[0])
	foreign := submit(peer.key, "foreign", peer.endpoints[0])
	var received atomic.Int32
	var failedID atomic.Value
	failedID.Store("")
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		attemptNumber := received.Add(1)
		wantedID := id
		if attemptNumber == 3 {
			wantedID = failedID.Load().(string)
		}
		verifyReceiverSignature(t, r, "receiver-fixture-signing", wantedID, owner.endpoints[0])
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Set-Cookie", "receiver-private-cookie")
		switch attemptNumber {
		case 1:
			w.Header().Set("Retry-After", "60")
			w.WriteHeader(http.StatusTooManyRequests)
			_, _ = w.Write([]byte(`{"code":429,"error_code":"rate_limited","message":"receiver-private-secret","token":"receiver-private-token","retryable":true}`))
		case 2:
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{"ok":true,"status":"success","message":"ok","unknown":"receiver-private-id"}`))
		case 3:
			w.WriteHeader(http.StatusBadRequest)
			_, _ = w.Write([]byte(`{"status":"failed","code":400}`))
		default:
			t.Error("unexpected duplicate receiver call")
		}
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{
		scope: destinationScope{owner.project, owner.endpoints[0]}, url: receiver.URL, secret: []byte("receiver-fixture-signing"),
	}, client: receiver.Client()}

	read := func(path, token, project string, want int) []byte {
		t.Helper()
		req, err := http.NewRequest(http.MethodGet, apiServer.URL+path, nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("X-Hookstride-Project", project)
		response, err := apiServer.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer response.Body.Close()
		raw, err := io.ReadAll(io.LimitReader(response.Body, 2*1024*1024))
		if err != nil || response.StatusCode != want {
			t.Fatalf("GET %s HTTP %d want %d: %s %v", path, response.StatusCode, want, raw, err)
		}
		if strings.HasPrefix(path, privateHistoryV2Base) && response.Header.Get(privateHistoryV2Marker) != "1" {
			t.Fatal("missing private v2 history marker")
		}
		if strings.Contains(string(raw), "receiver-private") || strings.Contains(string(raw), "receiver-fixture-signing") {
			t.Fatal("receiver response contained private diagnostics")
		}
		return raw
	}
	graph := func(window string, expected [3]int64) {
		t.Helper()
		raw := read(privateHistoryV2Base+"delivery-throughput/?window="+window, dashboard, owner.project, 200)
		var throughput throughputSnapshot
		if json.Unmarshal(raw, &throughput) != nil || len(throughput.Buckets) != throughputWindows[window].buckets {
			t.Fatalf("invalid graph %s", raw)
		}
		var totals [3]int64
		for _, b := range throughput.Buckets {
			totals[0] += b.Delivered
			totals[1] += b.Retried
			totals[2] += b.Failed
		}
		if totals != expected {
			t.Fatalf("graph %s: got %v want %v", window, totals, expected)
		}
	}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, id, 1, 429, "retry", "pending")
	graph("1h", [3]int64{0, 1, 0})
	runClaim(t, ctx, worker, false)
	makeDue(t, ctx, pool, id)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, id, 2, 200, "delivered", "delivered")
	failed := submit(owner.key, "failure-response-fixture", owner.endpoints[0])
	failedID.Store(failed)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, failed, 1, 400, "failed", "failed")
	runClaim(t, ctx, worker, false)
	if received.Load() != 3 {
		t.Fatalf("unexpected signed receipt count %d", received.Load())
	}
	type attempt struct {
		Number       int               `json:"attempt_number"`
		HTTP         int               `json:"status_code"`
		Body         string            `json:"response_body"`
		State        *string           `json:"response_body_state"`
		Signing      string            `json:"request_signing_protocol"`
		Headers      map[string]string `json:"request_headers"`
		ResponseTime *float64          `json:"receiver_response_ms"`
	}
	var detail struct {
		ID       string          `json:"id"`
		Status   string          `json:"status"`
		HTTP     int             `json:"last_http_status"`
		Payload  json.RawMessage `json:"payload"`
		Attempts []attempt       `json:"attempts"`
	}
	for _, route := range []struct{ path, key string }{
		{privateHistoryV2Base + "events/" + id + "/", dashboard},
		{"/api/v2/events/" + id + "/", owner.key},
	} {
		raw := read(route.path, route.key, owner.project, 200)
		if json.Unmarshal(raw, &detail) != nil || detail.ID != id || detail.Status != "delivered" ||
			detail.HTTP != 200 || string(detail.Payload) != `{"sequence":1}` || len(detail.Attempts) != 2 {
			t.Fatalf("signed delivery detail mismatch %s", raw)
		}
		for index, code := range []int{200, 429} {
			a := detail.Attempts[index]
			if a.Number != 2-index || a.HTTP != code || a.State == nil || *a.State != "redacted_json" ||
				a.Signing != "hookstride_hmac" || a.Headers["X-Webhook-Signature"] != "[REDACTED]" || a.ResponseTime == nil {
				t.Fatalf("attempt evidence missing %+v", a)
			}
			var body map[string]any
			if json.Unmarshal([]byte(a.Body), &body) != nil {
				t.Fatal("response excerpt invalid")
			}
			if code == 429 && (body["code"] != float64(429) || body["error_code"] != "rate_limited" || body["message"] != responseRedacted || body["retryable"] != true) {
				t.Fatalf("unsafe or missing retry excerpt %+v", body)
			}
			if code == 200 && (body["ok"] != true || body["status"] != "success" || body["message"] != "ok") {
				t.Fatalf("missing success excerpt %+v", body)
			}
		}
	}
	read(privateHistoryV2Base+"events/"+foreign+"/", dashboard, owner.project, 404)
	read("/api/v2/events/"+id+"/", peer.key, peer.project, 404)
	read(privateHistoryV2Base+"events/"+id+"/", dashboard, peer.project, 401)
	export := read(privateHistoryV2Base+"events/export/?export_type=json", dashboard, owner.project, 200)
	if !strings.Contains(string(export), "rate_limited") || strings.Contains(string(export), foreign) {
		t.Fatal("safe scoped JSON export lost receiver diagnostic")
	}
	for _, window := range []string{"1h", "24h", "7d", "30d"} {
		graph(window, [3]int64{1, 0, 1})
	}
	raw := read(privateHistoryV2Base+"delivery-metrics/?days=1", dashboard, owner.project, 200)
	var metrics deliveryMetricsSnapshot
	if json.Unmarshal(raw, &metrics) != nil || metrics.Events.Total != 2 || metrics.Events.Delivered != 1 ||
		metrics.Events.Failed != 1 || metrics.Events.RecoveredAfterRetry != 1 || metrics.Events.TerminalSuccessRate == nil ||
		*metrics.Events.TerminalSuccessRate != 50 || metrics.Events.EndToEndP95MS == nil ||
		metrics.Attempts.Total != 3 || metrics.Queue.Retrying != 0 || metrics.Queue.Failed != 1 {
		t.Fatalf("actual delivery observability mismatch %s", raw)
	}
	// Invalid direct inserts cannot bypass the fixed vocabulary or invent a
	// body for no HTTP response. Old explicit-column inserts remain readable.
	old := seedDelivery(t, ctx, store, owner)
	// Use an actual INSERT-only fixture login, just as the restricted fleet
	// worker has INSERT but not SELECT or UPDATE on this table. This validates
	// the schema constraint under reduced privilege, not deployed RLS.
	role := "response_evidence_" + strings.ReplaceAll(old, "-", "")
	identifier := pgx.Identifier{role}.Sanitize()
	const fixturePassword = "disposable-response-evidence"
	for _, statement := range []string{
		"CREATE ROLE " + identifier + " LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '" + fixturePassword + "'",
		"GRANT USAGE ON SCHEMA hookstride_data TO " + identifier,
		"GRANT INSERT ON hookstride_data.delivery_attempts TO " + identifier,
	} {
		if _, err := pool.Exec(ctx, statement); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() {
		if _, err := pool.Exec(ctx, "DROP OWNED BY "+identifier+"; DROP ROLE "+identifier, pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Error(err)
		}
	})
	config, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	config.ConnConfig.User, config.ConnConfig.Password = role, fixturePassword
	writer, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	defer writer.Close()
	if _, err := writer.Exec(ctx, "SELECT * FROM hookstride_data.delivery_attempts"); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("INSERT-only fixture unexpectedly read attempts: %v", err)
	}
	insert := `INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,response_body_excerpt,response_body_state) VALUES($1::uuid,1,$2,'failed',1,1,$3::jsonb,$4)`
	for _, bad := range []struct {
		status any
		body   string
		state  string
	}{
		{400, `{"message":"receiver-private-secret"}`, "redacted_json"},
		{400, `{"unknown":"ok"}`, "redacted_json"},
		{nil, `{"message":"ok"}`, "safe_text"},
		{799, `{"message":"ok"}`, "safe_text"},
		{400, `{"status":"failed"}`, "safe_text"},
		{400, `{"message":"ok"}`, "empty"},
	} {
		if _, err := writer.Exec(ctx, insert, old, bad.status, bad.body, bad.state); err == nil {
			t.Fatal("database accepted unsafe diagnostic state")
		} else {
			var pgErr interface{ SQLState() string }
			if !errors.As(err, &pgErr) || pgErr.SQLState() != "23514" {
				t.Fatalf("expected check violation: %v", err)
			}
		}
	}
	if _, err := writer.Exec(ctx, insert, old, 400, `{"status":"failed","code":400}`, "redacted_json"); err != nil {
		t.Fatalf("restricted writer could not record safe evidence: %v", err)
	}
	old = seedDelivery(t, ctx, store, owner)
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us) VALUES($1::uuid,1,200,'delivered',1,1)`, old); err != nil {
		t.Fatal(err)
	}
	raw = read(privateHistoryV2Base+"events/"+old+"/", dashboard, owner.project, 200)
	if json.Unmarshal(raw, &detail) != nil || len(detail.Attempts) != 1 || detail.Attempts[0].State != nil || detail.Attempts[0].Body != "" {
		t.Fatalf("old row acquired invented diagnostics %s", raw)
	}
	// Repeat the additive installer against retained evidence. A historical
	// insert before this migration has no body columns; rehearse that exact
	// shape in a rollback-only SQL transaction, with the old row retained.
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatalf("repeat installation failed: %v", err)
	}
	raw = read(privateHistoryV2Base+"events/"+id+"/", dashboard, owner.project, 200)
	if !strings.Contains(string(raw), "rate_limited") {
		t.Fatal("idempotent schema initialization changed retained evidence")
	}
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, `ALTER TABLE hookstride_data.delivery_attempts DROP COLUMN response_body_state, DROP COLUMN response_body_excerpt; DROP FUNCTION hookstride_data.safe_response_body_state(smallint,text,jsonb); DROP FUNCTION hookstride_data.valid_response_body_excerpt(jsonb)`, pgx.QueryExecModeSimpleProtocol); err != nil {
		_ = tx.Rollback(ctx)
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, deliverySchema, pgx.QueryExecModeSimpleProtocol); err != nil {
		_ = tx.Rollback(ctx)
		t.Fatalf("forward migration from old column shape: %v", err)
	}
	var unknown bool
	if err := tx.QueryRow(ctx, `SELECT response_body_excerpt IS NULL AND response_body_state IS NULL FROM hookstride_data.delivery_attempts WHERE event_id=$1::uuid`, old).Scan(&unknown); err != nil || !unknown {
		_ = tx.Rollback(ctx)
		t.Fatalf("historical row fabricated on forward migration: %v", err)
	}
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	// A rollback-only transaction introduces malformed historical rows as
	// if a partial schema had existed before its NOT VALID constraints.
	// Both scoped detail and the real detailed-export read must return
	// unknown, not leak stored text or manufacture an empty response.
	tx, err = pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `ALTER TABLE hookstride_data.delivery_attempts DROP CONSTRAINT delivery_attempt_response_state_safe, DROP CONSTRAINT delivery_attempt_response_excerpt_safe`); err != nil {
		t.Fatal(err)
	}
	for _, invalid := range []struct {
		status      any
		state, body string
	}{
		{200, "redacted_json", `{"message":"receiver-private-raw"}`},
		{200, "redacted_json", `{"status":"ok","unknown":"receiver-private-raw"}`},
		{200, "safe_text", `{"message":"receiver-private-raw"}`},
		{200, "redacted_json", `{"code":1e100000}`},
		{200, "redacted_json", `{"code":200.0}`},
		{200, "empty", `{"message":"ok"}`},
		{200, "receiver-private-state", `{"message":"ok"}`},
		{nil, "safe_text", `{"message":"ok"}`},
		{200, "redacted_json", `{"message":"` + strings.Repeat("receiver-private", 10000) + `"}`},
	} {
		if _, err := tx.Exec(ctx, `UPDATE hookstride_data.delivery_attempts SET http_status=$2,response_body_state=$3,response_body_excerpt=$4::jsonb WHERE event_id=$1::uuid`, old, invalid.status, invalid.state, invalid.body); err != nil {
			t.Fatal(err)
		}
		raw, err := queryEventDetail(ctx, tx, digest, old)
		if err != nil || strings.Contains(string(raw), "receiver-private") || json.Unmarshal(raw, &detail) != nil || len(detail.Attempts) != 1 || detail.Attempts[0].State != nil || detail.Attempts[0].Body != "" {
			t.Fatalf("malformed old diagnostic exposed on detail: %v", err)
		}
		result := eventExport{}
		budget := maxExportRecordBytes
		summaries := json.RawMessage(`[{"id":"` + old + `"}]`)
		if err := readExportDetails(ctx, tx, digest, summaries, &result, &budget, false); err != nil || len(result.Results) != 1 || strings.Contains(string(result.Results[0]), "receiver-private") || json.Unmarshal(result.Results[0], &detail) != nil || len(detail.Attempts) != 1 || detail.Attempts[0].State != nil || detail.Attempts[0].Body != "" {
			t.Fatalf("malformed old diagnostic exposed on export: %v", err)
		}
		if _, err := queryEventDetail(ctx, tx, digest, foreign); !errors.Is(err, errNotFound) {
			t.Fatalf("malformed diagnostic bypassed foreign tenant scope: %v", err)
		}
	}
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	// Age only the successful event and its actual retained attempt evidence;
	// the existing retention transaction removes both without a receipt or
	// other tenant deletion.
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET created_at=now()-interval '8 days' WHERE id=$1::uuid`, id); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.delivery_attempts SET finished_at=now()-interval '8 days' WHERE event_id=$1::uuid`, id); err != nil {
		t.Fatal(err)
	}
	if count, _, err := pruneDeliveryHistory(ctx, pool, owner.project); err != nil || count != 1 {
		t.Fatalf("retention expected one aged event: %d %v", count, err)
	}
	read(privateHistoryV2Base+"events/"+id+"/", dashboard, owner.project, 404)
	raw = read(privateHistoryV2Base+"events/export/?export_type=json", dashboard, owner.project, 200)
	if strings.Contains(string(raw), "rate_limited") {
		t.Fatal("pruned response excerpt remained in export")
	}
	if err := pool.QueryRow(ctx, `SELECT NOT EXISTS(SELECT FROM hookstride_data.delivery_attempts WHERE event_id=$1::uuid) AND EXISTS(SELECT FROM hookstride_data.acceptance_receipts WHERE project_id=$2::uuid AND idempotency_key='receiver-response-fixture') AND EXISTS(SELECT FROM hookstride_data.events WHERE id=$3::uuid)`, id, owner.project, foreign).Scan(&unknown); err != nil || !unknown {
		t.Fatalf("retention evidence/receipt/foreign-scope mismatch: %v", err)
	}
}
