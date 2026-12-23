package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestHistoricalOutboundBudgetDenialConfirmsOnlyExactScopedReceipt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner, other := seedTenant(t, ctx, pool, 20), seedTenant(t, ctx, pool, 20)
	key := sha256.Sum256([]byte(owner.key))
	over := numericExpansionFixture(9)
	// Construct a receipt using the former direct-store contract. The
	// canonical bytes are available solely for historical fingerprinting.
	seed := func(items []delivery, scope, idem string, detail bool) []event {
		t.Helper()
		normalized, err := normalizeDeliveries(items)
		if !errors.Is(err, errStoredPayloadBudget) {
			t.Fatalf("fixture not over-budget: %v", err)
		}
		raw, err := json.Marshal(normalized)
		if err != nil {
			t.Fatal(err)
		}
		accepted, duplicate, err := store.accept(ctx, key, acceptance{Scope: scope, Key: idem, Fingerprint: sha256.Sum256(raw), Deliveries: normalized, WithDetail: detail})
		if err != nil || duplicate || len(accepted) != len(items) {
			t.Fatalf("historical receipt fixture: %v", err)
		}
		return accepted
	}
	single := seed([]delivery{{owner.endpoints[0], "fixture.historical", json.RawMessage(over)}}, owner.endpoints[0], "old", true)
	fan := seed([]delivery{{owner.endpoints[0], "fixture.historical", json.RawMessage(over)}, {owner.endpoints[1], "fixture.historical", json.RawMessage(over)}}, "fanout", "old-fanout", false)
	handler := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	body := fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.historical","payload":%s}`, owner.endpoints[0], over)
	got := creditRequest(handler, "POST", "/api/v2/events/", owner.key, "old", body)
	if got.Code != 200 || !strings.Contains(got.Body.String(), single[0].ID) || !strings.Contains(got.Body.String(), "stored_payload_budget") {
		t.Fatalf("historical retry lost receipt: %d %.512s", got.Code, got.Body.String())
	}
	for _, tc := range []struct {
		key, idem, body string
		want            int
	}{
		{owner.key, "never-accepted", body, 400},
		{other.key, "old", body, 400},
		{owner.key, "old", strings.Replace(body, "fixture.historical", "fixture.changed", 1), 409},
		{owner.key, "", body, 400},
	} {
		got := creditRequest(handler, "POST", "/api/v2/events/", tc.key, tc.idem, tc.body)
		if got.Code != tc.want || strings.Contains(got.Body.String(), single[0].ID) {
			t.Fatalf("unsafe receipt response %d %.512s", got.Code, got.Body.String())
		}
	}
	batch := fmt.Sprintf(`{"endpoints":[%q,%q],"event_type":"fixture.historical","payload":%s}`, owner.endpoints[1], owner.endpoints[0], over)
	got = creditRequest(handler, "POST", "/api/v2/events/fanout/", owner.key, "old-fanout", batch)
	if got.Code != 200 || !strings.Contains(got.Body.String(), fan[0].ID) || !strings.Contains(got.Body.String(), fan[1].ID) {
		t.Fatalf("historical fanout retry lost exact receipt: %d %.512s", got.Code, got.Body.String())
	}
	// A forged bound context must not bypass the exact key and certificate
	// checks just to confirm an old receipt.
	forged := context.WithValue(ctx, boundMTLSContextKey{}, boundMTLSIdentity{})
	if _, err := store.readHistoricalOutboundReceipt(forged, key, acceptance{Scope: owner.endpoints[0], Key: "old"}); !errors.Is(err, errAuthorization) {
		t.Fatalf("forged binding: %v", err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.api_keys SET revoked_at=now() WHERE digest=$1", key[:]); err != nil {
		t.Fatal(err)
	}
	got = creditRequest(handler, "POST", "/api/v2/events/", owner.key, "old", body)
	if got.Code != 401 || strings.Contains(got.Body.String(), single[0].ID) {
		t.Fatalf("revoked key exposed historical receipt: %d", got.Code)
	}
	var events, receipts, used int
	if err := pool.QueryRow(ctx, `SELECT
		(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
		(SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1),
		(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1)
	`, owner.project).Scan(&events, &receipts, &used); err != nil || events != 3 || receipts != 2 || used != 3 {
		t.Fatalf("historical retry changed accounting %d/%d/%d: %v", events, receipts, used, err)
	}
}

func TestHistoricalSignedInboundAndBatchBudgetDenialConfirmsOnlyCommittedReceipt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 20)
	source := inboundSource{ID: owner.endpoints[0], Project: owner.project, Provider: "custom", Secret: "synthetic-source-secret", Routes: []inboundRoute{{Pattern: "*", Destination: owner.endpoints[0]}}}
	batchSource := inboundSource{ID: owner.endpoints[1], Project: owner.project, Provider: "gocardless", Secret: "synthetic-batch-secret", Routes: []inboundRoute{{Pattern: "*", Destination: owner.endpoints[0]}}}
	handler := (api{sources: map[string]inboundSource{source.ID: source, batchSource.ID: batchSource}, inbound: newGroupedIntake(store)}).routes()
	body := `{"type":"fixture.historical","id":"historical","payload":` + numericExpansionFixture(9) + "}"
	msg, err := parseInbound(source, []byte(body))
	if !errors.Is(err, errStoredPayloadBudget) {
		t.Fatalf("expected signed budget error: %v", err)
	}
	msg.Destinations = []string{owner.endpoints[0]}
	prior, err := store.acceptInbound(ctx, source, msg)
	if err != nil || prior.Duplicate {
		t.Fatalf("historical inbound fixture: %v", err)
	}
	submit := func(src inboundSource, raw string, valid bool, want int) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest("POST", "/ingest/v1/"+src.ID+"/", strings.NewReader(raw))
		r.Header.Set("Content-Type", "application/json")
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		if src.Provider == "custom" {
			r.Header.Set("X-Webhook-Timestamp", stamp)
			if valid {
				r.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, src.Secret, stamp+"."+raw))
			}
		} else if valid {
			r.Header.Set("Webhook-Signature", testMAC(sha256.New, src.Secret, raw))
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("signed receipt HTTP %d want %d %.512s", w.Code, want, w.Body.String())
		}
		return w
	}
	got := submit(source, body, true, 200)
	var result inboundResult
	if json.Unmarshal(got.Body.Bytes(), &result) != nil || result.ID != prior.ID || !result.Duplicate {
		t.Fatal("historical signed receipt not confirmed")
	}
	submit(source, body, false, 401)
	submit(source, strings.Replace(body, `"historical"`, `"new-key"`, 1), true, 400)
	submit(source, strings.Replace(body, "fixture.historical", "fixture.changed", 1), true, 409)
	// A signed callback containing two records may hit the total budget even
	// if each was individually accepted by the old implementation.
	batch := fmt.Sprintf(`{"events":[{"id":"one","resource_type":"payments","action":"created","number":%s},{"id":"two","resource_type":"payments","action":"created","number":%s}]}`, numericExpansionFixture(5), numericExpansionFixture(5))
	messages, err := parseInboundBatch(batchSource, []byte(batch))
	if !errors.Is(err, errStoredPayloadBudget) || len(messages) != 2 {
		t.Fatalf("historical batch identities missing: %v", err)
	}
	for i := range messages {
		messages[i].Destinations = []string{owner.endpoints[0]}
	}
	accepted, err := store.acceptInboundBatch(ctx, batchSource, messages)
	if err != nil || len(accepted) != 2 {
		t.Fatalf("historical batch fixture: %v", err)
	}
	got = submit(batchSource, batch, true, 200)
	if !strings.Contains(got.Body.String(), accepted[0].ID) || !strings.Contains(got.Body.String(), accepted[1].ID) {
		t.Fatal("batch lost exact receipts")
	}
	submit(batchSource, strings.Replace(batch, `"two"`, `"new"`, 1), true, 400)
	submit(batchSource, strings.Replace(batch, `"created"`, `"changed"`, 1), true, 409)
	submit(batchSource, batch, false, 401)
	var events, receipts, used int
	if err := pool.QueryRow(ctx, `SELECT
		(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
		(SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1),
		(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1)
	`, owner.project).Scan(&events, &receipts, &used); err != nil || events != 3 || receipts != 3 || used != 3 {
		t.Fatalf("historical signed retries recharged %d/%d/%d %v", events, receipts, used, err)
	}
}
