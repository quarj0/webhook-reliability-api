package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func testInboundReceiptEvidenceV2Scopes(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 20)
	peer := seedTenant(t, ctx, pool, 20)
	managed := seedManagedLoadSources(t, ctx, pool, owner)
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + owner.project))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES($1,$2)`, owner.project, digest[:]); err != nil {
		t.Fatal(err)
	}
	handler := api{managedSources: managed, publicManagedIngress: true, publicV2API: true,
		inbound: newGroupedIntake(store), reads: store}.routes()
	submit := func(valid bool) inboundResult {
		t.Helper()
		req, err := signedLoadRequest(ctx, "http://fixture.invalid", owner.endpoints[0], "custom", 73)
		if err != nil {
			t.Fatal(err)
		}
		req.URL.Path = "/ingest/v2/" + owner.endpoints[0] + "/"
		if !valid {
			req.Header.Del("X-Webhook-Signature")
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if !valid {
			if w.Code != http.StatusUnauthorized {
				t.Fatalf("invalid signature accepted: %d %s", w.Code, w.Body.String())
			}
			return inboundResult{}
		}
		var value inboundResult
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &value) != nil || value.ID == "" {
			t.Fatalf("signed v2 acceptance: %d %s", w.Code, w.Body.String())
		}
		return value
	}
	submit(false)
	var unauthorizedReceipts int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1`, owner.project).Scan(&unauthorizedReceipts); err != nil || unauthorizedReceipts != 0 {
		t.Fatalf("invalid signature created receipt: %d %v", unauthorizedReceipts, err)
	}
	first := submit(true)
	if first.Duplicate || first.Routed != 1 {
		t.Fatalf("unexpected first receipt %+v", first)
	}
	var eventID string
	if err := pool.QueryRow(ctx, `SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND idempotency_key=$2`, owner.project, "inbound:"+first.ID).Scan(&eventID); err != nil {
		t.Fatal(err)
	}
	read := func(path, key, project string, code int) map[string]any {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, path, nil)
		req.Header.Set("Authorization", "Bearer "+key)
		req.Header.Set("X-Hookstride-Project", project)
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != code {
			t.Fatalf("detail %d want %d %s", w.Code, code, w.Body.String())
		}
		var value map[string]any
		if code == 200 {
			if err := json.Unmarshal(w.Body.Bytes(), &value); err != nil {
				t.Fatal(err)
			}
			if strings.Contains(w.Body.String(), "disposable-managed-source-signing-secret") ||
				strings.Contains(w.Body.String(), "fingerprint") || strings.Contains(w.Body.String(), "external_id") {
				t.Fatal("private receipt key evidence exposed")
			}
		}
		return value
	}
	path := "/api/v2/events/" + eventID + "/"
	private := privateHistoryV2Base + "events/" + eventID + "/"
	before := read(path, owner.key, owner.project, 200)["inbound_receipt"].(map[string]any)
	if before["id"] != first.ID || before["source_id"] != owner.endpoints[0] ||
		before["route_count"] != float64(1) || before["verified_provider"] != "custom" ||
		before["verification_scheme"] != "timestamp_hmac_sha256" {
		t.Fatalf("missing exact receipt evidence %+v", before)
	}
	if raw, ok := before["received_at"].(string); !ok {
		t.Fatal("missing actual receipt time")
	} else if parsed, err := time.Parse(time.RFC3339Nano, raw); err != nil || time.Since(parsed) > time.Minute {
		t.Fatalf("incorrect receipt time: %q %v", raw, err)
	}
	again := submit(true)
	if !again.Duplicate || again.ID != first.ID {
		t.Fatalf("retry did not preserve receipt %+v", again)
	}
	after := read(private, token, owner.project, 200)["inbound_receipt"].(map[string]any)
	if after["received_at"] != before["received_at"] || after["verification_scheme"] != before["verification_scheme"] {
		t.Fatalf("duplicate changed accepted evidence %+v -> %+v", before, after)
	}
	read(path, peer.key, owner.project, 404)
	read(private, token, peer.project, 401)

	// Even malformed durable linkage cannot cross project, or source, or
	// exploit non-unique historical UUIDs. Matched event ownership alone is
	// insufficient to authorize a different receipt.
	foreign := seedDelivery(t, ctx, store, peer)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET source_id=$2,idempotency_key=$3 WHERE id=$1`,
		foreign, owner.endpoints[0], "inbound:"+first.ID); err != nil {
		t.Fatal(err)
	}
	if value := read("/api/v2/events/"+foreign+"/", peer.key, peer.project, 200)["inbound_receipt"]; value != nil {
		t.Fatalf("cross-project receipt leaked %+v", value)
	}
	wrongSource := seedDelivery(t, ctx, store, owner)
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET source_id=$2,idempotency_key=$3 WHERE id=$1`,
		wrongSource, owner.endpoints[1], "inbound:"+first.ID); err != nil {
		t.Fatal(err)
	}
	if value := read("/api/v2/events/"+wrongSource+"/", owner.key, owner.project, 200)["inbound_receipt"]; value != nil {
		t.Fatalf("cross-source receipt leaked %+v", value)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.events SET idempotency_key='inbound:not-a-uuid' WHERE id=$1`, wrongSource); err != nil {
		t.Fatal(err)
	}
	if value := read("/api/v2/events/"+wrongSource+"/", owner.key, owner.project, 200)["inbound_receipt"]; value != nil {
		t.Fatal("malformed key resolved")
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.inbound_receipts(project_id,source_id,id,external_id,fingerprint,routed)
	  VALUES($1,$2,$3,'ambiguous-historical-receipt',$4,1)`, owner.project, owner.endpoints[0], first.ID, make([]byte, 32)); err != nil {
		t.Fatal(err)
	}
	if value := read(path, owner.key, owner.project, 200)["inbound_receipt"]; value != nil {
		t.Fatalf("ambiguous receipt was treated as exact %+v", value)
	}
}

func testInboundReceiptEvidenceFanoutAndBatch(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	custom := inboundSource{ID: tenant.project, Project: tenant.project, Provider: "custom", Secret: "fixture-only-source",
		Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}, {Pattern: "*", Destination: tenant.endpoints[1]}}}
	batch := inboundSource{ID: tenant.endpoints[0], Project: tenant.project, Provider: "gocardless", Secret: "fixture-only-batch",
		Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}}}
	handler := api{sources: map[string]inboundSource{custom.ID: custom, batch.ID: batch}, inbound: store, reads: store, publicV2API: true}.routes()
	request := func(source inboundSource, raw string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, "/ingest/v1/"+source.ID+"/", strings.NewReader(raw))
		req.Header.Set("Content-Type", "application/json")
		if source.Provider == "custom" {
			stamp := strconv.FormatInt(time.Now().Unix(), 10)
			req.Header.Set("X-Webhook-Timestamp", stamp)
			req.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, source.Secret, stamp+"."+raw))
		} else {
			req.Header.Set("Webhook-Signature", testMAC(sha256.New, source.Secret, raw))
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != 200 {
			t.Fatalf("signed acceptance %d %s", w.Code, w.Body.String())
		}
		return w
	}
	var accepted inboundResult
	if err := json.Unmarshal(request(custom, `{"id":"fanout","type":"sale.created"}`).Body.Bytes(), &accepted); err != nil || accepted.Routed != 2 {
		t.Fatalf("fanout: %+v %v", accepted, err)
	}
	var batchResults struct {
		Events []inboundResult `json:"events"`
	}
	raw := `{"events":[{"id":"E1","resource_type":"payments","action":"confirmed"},{"id":"E2","resource_type":"payments","action":"failed"}]}`
	if err := json.Unmarshal(request(batch, raw).Body.Bytes(), &batchResults); err != nil || len(batchResults.Events) != 2 {
		t.Fatalf("batch: %+v %v", batchResults, err)
	}
	all := append([]inboundResult{accepted}, batchResults.Events...)
	key := sha256.Sum256([]byte(tenant.key))
	for _, result := range all {
		rows, err := pool.Query(ctx, `SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND idempotency_key=$2 ORDER BY id`, tenant.project, "inbound:"+result.ID)
		if err != nil {
			t.Fatal(err)
		}
		var ids []string
		for rows.Next() {
			var id string
			if err := rows.Scan(&id); err != nil {
				t.Fatal(err)
			}
			ids = append(ids, id)
		}
		rows.Close()
		if err := rows.Err(); err != nil || len(ids) != result.Routed {
			t.Fatalf("receipt linked events=%d want=%d %v", len(ids), result.Routed, err)
		}
		for _, id := range ids {
			raw, err := store.lookup(ctx, key, id)
			if err != nil {
				t.Fatal(err)
			}
			var detail map[string]any
			if err := json.Unmarshal(raw, &detail); err != nil {
				t.Fatal(err)
			}
			receipt := detail["inbound_receipt"].(map[string]any)
			wantProvider, wantScheme := "gocardless", "hmac_sha256"
			if result.ID == accepted.ID {
				wantProvider, wantScheme = "custom", "timestamp_hmac_sha256"
			}
			if receipt["id"] != result.ID || receipt["route_count"] != float64(result.Routed) ||
				receipt["verified_provider"] != wantProvider || receipt["verification_scheme"] != wantScheme || receipt["received_at"] == nil {
				t.Fatalf("wrong fanout/batch receipt %+v", receipt)
			}
		}
	}
	// Internal older writer/direct-store path never attested HTTP verification.
	msg, err := parseInbound(custom, []byte(`{"id":"old-writer","type":"sale.created"}`))
	if err != nil {
		t.Fatal(err)
	}
	old, err := store.acceptInbound(ctx, custom, msg)
	if err != nil {
		t.Fatal(err)
	}
	var id string
	if err := pool.QueryRow(ctx, `SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND idempotency_key=$2 LIMIT 1`, tenant.project, "inbound:"+old.ID).Scan(&id); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.inbound_receipts SET accepted_at=NULL WHERE project_id=$1 AND source_id=$2 AND id=$3`, tenant.project, custom.ID, old.ID); err != nil {
		t.Fatal(err)
	}
	rawDetail, err := store.lookup(ctx, key, id)
	if err != nil {
		t.Fatal(err)
	}
	var detail map[string]any
	if err := json.Unmarshal(rawDetail, &detail); err != nil {
		t.Fatal(err)
	}
	receipt := detail["inbound_receipt"].(map[string]any)
	if receipt["route_count"] != float64(2) || receipt["received_at"] != nil || receipt["verified_provider"] != nil || receipt["verification_scheme"] != nil {
		t.Fatalf("historical evidence invented %+v", receipt)
	}
}

func testInboundReceiptEvidenceHeld(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 1)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 0, 8, tenant)
	managed, err := configureRuntimeManagedInbound(pool, "", base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{19}, 32)), true, true, true, false)
	if err != nil {
		t.Fatal(err)
	}
	source := inboundSource{ID: tenant.endpoints[1], Project: tenant.project, Provider: "custom", Secret: "fixture-only-hold-secret",
		Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}, {Pattern: "*", Destination: tenant.endpoints[1]}}}
	plain, err := json.Marshal(source)
	if err != nil {
		t.Fatal(err)
	}
	nonce := bytes.Repeat([]byte{23}, managed.cipher.NonceSize())
	snapshot := managed.cipher.Seal(nonce, nonce, plain, []byte("hookstride:go-inbound:v1:"+source.Project+":"+source.ID))
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at)
	  VALUES($1,$2,$3,clock_timestamp()+interval '1 hour')`, source.ID, source.Project, snapshot); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '1 hour')`, source.Project); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	handler := api{publicV2API: true, publicManagedIngress: true, managedSources: managed, inbound: newGroupedIntake(store), reads: store}.routes()
	body := `{"id":"held","type":"fixture.created","payload":{"amount":1}}`
	stamp := strconv.FormatInt(time.Now().Unix(), 10)
	req := httptest.NewRequest(http.MethodPost, "/ingest/v2/"+source.ID+"/", strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Webhook-Timestamp", stamp)
	req.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, source.Secret, stamp+"."+body))
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, req)
	var accepted inboundResult
	if w.Code != 202 || json.Unmarshal(w.Body.Bytes(), &accepted) != nil || accepted.Status != heldCreditStatus || accepted.Routed != 2 {
		t.Fatalf("invalid held signed receipt %d %s", w.Code, w.Body.String())
	}
	expectCreditCounts(t, ctx, pool, workspace, 0, 2, 0)
	var id string
	if err := pool.QueryRow(ctx, `SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND idempotency_key=$2 LIMIT 1`, tenant.project, "inbound:"+accepted.ID).Scan(&id); err != nil {
		t.Fatal(err)
	}
	key := sha256.Sum256([]byte(tenant.key))
	raw, err := store.lookup(ctx, key, id)
	if err != nil {
		t.Fatal(err)
	}
	var detail map[string]any
	if err := json.Unmarshal(raw, &detail); err != nil {
		t.Fatal(err)
	}
	receipt := detail["inbound_receipt"].(map[string]any)
	if detail["status"] != heldCreditStatus || receipt["id"] != accepted.ID || receipt["route_count"] != float64(2) ||
		receipt["verification_scheme"] != "timestamp_hmac_sha256" || receipt["received_at"] == nil {
		t.Fatalf("held receipt missing observed evidence %+v", receipt)
	}
}
