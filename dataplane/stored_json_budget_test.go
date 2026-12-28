package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func numericExpansionFixture(count int) string {
	parts := make([]string, count)
	for i := range parts {
		parts[i] = "1e131071"
	}
	return "[" + strings.Join(parts, ",") + "]"
}

func TestStoredJSONNumericBudgetDoesNotExpandOrChangeSupportedNumbers(t *testing.T) {
	allowed := numericExpansionFixture(5)
	if raw, err := canonicalPayload(json.RawMessage(allowed)); err != nil || string(raw) != allowed {
		t.Fatalf("existing large compact numeric payload must survive: %v", err)
	}
	for _, raw := range []string{
		numericExpansionFixture(9), `1e131072`, `1e-16384`, `1e99999999999`,
	} {
		if _, err := canonicalPayload(json.RawMessage(raw)); !errors.Is(err, errStoredPayloadBudget) {
			t.Fatalf("unbounded PostgreSQL materialization accepted: %v", err)
		}
	}
	for _, raw := range []string{`1e-16383`, `-1.2345e3`, `0`, `[0.0000123,1.2e-3]`} {
		if _, err := canonicalPayload(json.RawMessage(raw)); err != nil {
			t.Fatalf("bounded numeric value rejected: %v", err)
		}
	}
}

func TestStoredJSONBudgetRejectsNumericAmplificationBeforeV2Debit(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	over := numericExpansionFixture(9)
	// Prove actual PostgreSQL materialization at a modest safe fixture size.
	var expanded int
	if err := pool.QueryRow(ctx, "SELECT octet_length($1::jsonb::text)", over).Scan(&expanded); err != nil || expanded <= maxStoredPayload {
		t.Fatalf("expected actual JSONB output above the bound, got %d: %v", expanded, err)
	}
	store := postgresStore{pool}
	handler := (api{publicV2API: true, writes: newGroupedIntake(store), reads: store}).routes()
	body := fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.number","payload":%s}`, tenant.endpoints[0], over)
	bad := creditRequest(handler, "POST", "/api/v2/events/", tenant.key, "large-numeric", body)
	if bad.Code != http.StatusBadRequest || !strings.Contains(bad.Body.String(), errStoredPayloadBudget.Error()) {
		t.Fatalf("large input not rejected at admission: %d", bad.Code)
	}
	fanout := fmt.Sprintf(`{"endpoints":[%q,%q],"event_type":"fixture.number","payload":%s}`, tenant.endpoints[0], tenant.endpoints[1], over)
	bad = creditRequest(handler, "POST", "/api/v2/events/fanout/", tenant.key, "large-fanout", fanout)
	if bad.Code != http.StatusBadRequest {
		t.Fatalf("large fanout not rejected: %d", bad.Code)
	}
	var events, receipts, debited int
	if err := pool.QueryRow(ctx, `SELECT
		(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1),
		(SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1),
		(SELECT COALESCE(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1)
	`, tenant.project).Scan(&events, &receipts, &debited); err != nil || events != 0 || receipts != 0 || debited != 0 {
		t.Fatalf("denied input changed ledger: %d %d %d %v", events, receipts, debited, err)
	}
	safeBody := fmt.Sprintf(`{"endpoint":%q,"event_type":"fixture.number","payload":%s}`, tenant.endpoints[0], numericExpansionFixture(5))
	accepted := creditRequest(handler, "POST", "/api/v2/events/", tenant.key, "large-numeric", safeBody)
	if accepted.Code != http.StatusCreated {
		t.Fatalf("within-budget retry was rejected: %d", accepted.Code)
	}
}

func TestStoredJSONBudgetRejectsSignedInboundBeforeReceipt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	source := inboundSource{ID: tenant.project, Project: tenant.project, Provider: "custom", Secret: "test-stored-budget-secret", Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}}}
	handler := (api{sources: map[string]inboundSource{source.ID: source}, inbound: postgresStore{pool}}).routes()
	submit := func(raw string, signature bool) int {
		body := `{"type":"booking.confirmed","id":"fixture","value":` + raw + "}"
		req := httptest.NewRequest("POST", "/ingest/v1/"+source.ID+"/", strings.NewReader(body))
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Webhook-Timestamp", stamp)
		if signature {
			req.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, source.Secret, stamp+"."+body))
		}
		out := httptest.NewRecorder()
		handler.ServeHTTP(out, req)
		return out.Code
	}
	if code := submit(numericExpansionFixture(9), false); code != http.StatusUnauthorized {
		t.Fatalf("signature was not verified first: %d", code)
	}
	if code := submit(numericExpansionFixture(9), true); code != http.StatusBadRequest {
		t.Fatalf("signed oversized storage materialization not rejected: %d", code)
	}
	var count int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1", tenant.project).Scan(&count); err != nil || count != 0 {
		t.Fatalf("signed denied fixture routed an event: %d %v", count, err)
	}
	if code := submit(numericExpansionFixture(5), true); code != http.StatusOK {
		t.Fatalf("valid signed payload rejected: %d", code)
	}
}

func TestStoredJSONBudgetBoundsBatchAndOverlappingTransformCopies(t *testing.T) {
	number := "1e131071"
	source := inboundSource{Provider: "gocardless"}
	body := fmt.Sprintf(`{"events":[{"id":"a","resource_type":"payments","action":"created","x":%s},{"id":"b","resource_type":"payments","action":"created","x":%s}]}`, numericExpansionFixture(5), numericExpansionFixture(5))
	if _, err := parseInboundBatch(source, []byte(body)); !errors.Is(err, errStoredPayloadBudget) {
		t.Fatalf("batch-wide expanded budget not enforced: %v", err)
	}
	raw := json.RawMessage(fmt.Sprintf(`{"a":%s,"b":%s,"c":%s,"d":%s}`, number, number, number, number))
	fields := []payloadField{{From: "nested", To: "whole"}}
	for _, name := range []string{"a", "b", "c", "d"} {
		fields = append(fields, payloadField{Path: []string{"nested", name}, To: name})
	}
	if _, err := projectInboundPayload(map[string]json.RawMessage{"nested": raw}, fields); !errors.Is(err, errStoredPayloadBudget) {
		t.Fatalf("overlapping transformation exceeded safe budget: %v", err)
	}
	destinations := make([]string, maxFanout)
	for i := range destinations {
		destinations[i] = strconv.Itoa(i)
	}
	msg := inboundMessage{Body: []byte(numericExpansionFixture(5)), Destinations: destinations}
	if err := validateStoredInboundWork([]inboundMessage{msg, msg}); !errors.Is(err, errStoredPayloadBudget) {
		t.Fatalf("aggregate batch fanout exceeded materialization budget: %v", err)
	}
}
