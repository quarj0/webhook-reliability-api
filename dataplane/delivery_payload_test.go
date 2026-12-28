package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func mappedDeliveryFixture(t *testing.T) deliveryPayloadContract {
	t.Helper()
	var c deliveryPayloadContract
	if err := json.Unmarshal([]byte(`{"payload_format":"mapped","field_map":{"data.amount":"payload.payment.total","data.id":"event.id","missing":"payload.obscure.field","flag":{"const":true},"tag":{"const":"<é>"}}}`), &c); err != nil {
		t.Fatal(err)
	}
	return c
}

func TestDeliveryContractPreviewMatchesSignedBody(t *testing.T) {
	contract := mappedDeliveryFixture(t)
	payload := json.RawMessage(`{"payment":{"total":9007199254740999},"ignored":"private"}`)
	token := "whdr_" + strings.Repeat("a", 64)
	project := "11111111-1111-1111-1111-111111111111"
	seen := 0
	a := api{publicProjectAPI: true, publicManagedIngress: true, previewAuthorization: func(ctx context.Context, digest [32]byte, requested string) error {
		seen++
		if requested != project || digest != sha256.Sum256([]byte(token+"\x00"+project)) {
			return errAuthorization
		}
		return nil
	}}
	handler := a.routes()
	reqData, _ := json.Marshal(payloadPreviewRequest{deliveryPayloadContract: contract, Payload: payload, EventType: "invoice.paid"})
	for _, tt := range []struct {
		path, key, project string
		want               int
	}{
		{"/api/v1/delivery-preview/", "whrk_fixture", project, 401},
		{"/api/v1/delivery-preview/", token, "22222222-2222-2222-2222-222222222222", 401},
		{"/go/api/v1/delivery-preview/", token, project, 404},
		{"/api/v1/delivery-preview/", token, project, 200},
		{privateDestinationToolsV2Base + "payload-preview/", "whrk_fixture", project, 401},
		{privateDestinationToolsV2Base + "payload-preview/", token, "22222222-2222-2222-2222-222222222222", 401},
		{"/go" + privateDestinationToolsV2Base + "payload-preview/", token, project, 404},
		{privateDestinationToolsV2Base + "payload-preview/", token, project, 200},
	} {
		req := httptest.NewRequest("POST", tt.path, bytes.NewReader(reqData))
		req.Header.Set("Authorization", "Bearer "+tt.key)
		req.Header.Set("X-Hookstride-Project", tt.project)
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		if (res.Header().Get(privateDestinationToolsV2Marker) == "1") != strings.HasPrefix(tt.path, privateDestinationToolsV2Base) {
			t.Fatal("wrong private destination tools marker")
		}
		if res.Code != tt.want {
			t.Fatalf("status for %s = %d; want %d", tt.path, res.Code, tt.want)
		}
		if res.Code != 200 {
			continue
		}
		var preview struct {
			Body  string
			Bytes int
		}
		if err := json.Unmarshal(res.Body.Bytes(), &preview); err != nil {
			t.Fatal(err)
		}
		job := deliveryJob{id: previewEventID, createdAt: previewCreatedAt, eventType: "invoice.paid", payload: payload}
		target := deliveryTarget{url: "https://example.com/webhook", secret: []byte("fixture-signing-key"), payloadContract: &contract, authMode: "api_key", credential: "fixture-receiver-key"}
		delivery, err := signedDeliveryRequest(context.Background(), target, job, time.Unix(1780000000, 0))
		if err != nil {
			t.Fatal(err)
		}
		body, err := io.ReadAll(delivery.Body)
		if err != nil {
			t.Fatal(err)
		}
		expected := `{"data":{"amount":9007199254740999,"id":"00000000-0000-4000-8000-000000000001"},"flag":true,"missing":null,"tag":"<é>"}`
		if string(body) != expected || string(body) != preview.Body || len(body) != preview.Bytes {
			t.Fatalf("preview and delivery differ: %q vs %q", preview.Body, body)
		}
		mac := hmac.New(sha256.New, target.secret)
		mac.Write([]byte("1780000000."))
		mac.Write(body)
		if delivery.Header.Get("X-Webhook-Signature") != "v1="+hex.EncodeToString(mac.Sum(nil)) || delivery.Header.Get("X-Api-Key") != target.credential {
			t.Fatal("signature or receiver credential missing")
		}
	}
	if seen != 4 {
		t.Fatalf("database authentication called %d times, want 4", seen)
	}
}

func TestDeliveryPayloadContractRejectsForbiddenOrAmplifiedMapping(t *testing.T) {
	job := deliveryJob{id: previewEventID, createdAt: previewCreatedAt, eventType: "test.event", payload: json.RawMessage(`{"id":1}`)}
	for _, raw := range []string{
		`{"payload_format":"mapped","field_map":{"object":"payload","object.id":"event.id"}}`,
		`{"payload_format":"mapped","field_map":{"constructor.key":"payload"}}`,
		`{"payload_format":"mapped","field_map":{"result":"payload.__proto__.key"}}`,
		`{"payload_format":"mapped","field_map":{"result":{"const":[]}}}`,
		`{"payload_format":"raw","field_map":{"result":"payload"}}`,
	} {
		var c deliveryPayloadContract
		if err := json.Unmarshal([]byte(raw), &c); err != nil {
			t.Fatal(err)
		}
		if _, err := renderDeliveryPayload(job, c); !errors.Is(err, errDeliveryPayloadContract) {
			t.Fatalf("invalid contract accepted: %s", raw)
		}
	}
	job.payload = json.RawMessage(`{"data":"` + strings.Repeat("x", 180<<10) + `"}`)
	c := deliveryPayloadContract{Format: "mapped", FieldMap: map[string]json.RawMessage{"first": json.RawMessage(`"payload.data"`), "second": json.RawMessage(`"payload.data"`)}}
	if _, err := renderDeliveryPayload(job, c); !errors.Is(err, errDeliveryPayloadContract) {
		t.Fatal("unsafe amplification was accepted")
	}
}

func largeNumericDeliveryMapping(literal string) map[string]json.RawMessage {
	fieldMap := make(map[string]json.RawMessage)
	for i := range 14 {
		fieldMap["constant_"+string(rune('a'+i))] = json.RawMessage(`{"const":` + literal + `}`)
	}
	return fieldMap
}

func TestDeliveryMappingBudgetIgnoresEquivalentNumberSpelling(t *testing.T) {
	compact := deliveryPayloadContract{Format: "mapped", FieldMap: largeNumericDeliveryMapping("1e300")}
	expanded := deliveryPayloadContract{Format: "mapped", FieldMap: largeNumericDeliveryMapping("1" + strings.Repeat("0", 300))}
	budgetExceeded := deliveryPayloadContract{Format: "mapped", FieldMap: largeNumericDeliveryMapping(strings.Repeat("1", 310))}
	if !compact.valid() || !expanded.valid() || budgetExceeded.valid() {
		t.Fatal("mapping budget must depend on canonical content, not exponent spelling")
	}
	job := deliveryJob{payload: json.RawMessage(`{}`)}
	want, err := renderDeliveryPayload(job, compact)
	if err != nil {
		t.Fatal(err)
	}
	got, err := renderDeliveryPayload(job, expanded)
	if err != nil || !bytes.Equal(got, want) {
		t.Fatalf("stored and preview renderings differ: %q vs %q, %v", got, want, err)
	}
}

func TestGoDeliveryFormatSnapshotRemainsPinnedOnRetry(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	id := seedDelivery(t, ctx, store, tenant)
	scope := destinationScope{project: tenant.project, destination: tenant.endpoints[0]}
	job, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	original := deliveryTarget{payloadContract: &deliveryPayloadContract{Format: "mapped", FieldMap: largeNumericDeliveryMapping("1e300")}, authMode: "bearer", credential: "nonpersistent-fixture"}
	forged := *job
	forged.lease = "22222222-2222-2222-2222-222222222222"
	if _, err := store.freezeDeliveryContract(ctx, forged, original); !errors.Is(err, errDeliveryLeaseExpired) {
		t.Fatalf("forged lease changed the snapshot: %v", err)
	}
	frozen, err := store.freezeDeliveryContract(ctx, *job, original)
	if err != nil || frozen.Contract == nil || frozen.Contract.Format != "mapped" || frozen.AuthMode != "bearer" {
		t.Fatalf("could not pin first contract: %+v, %v", frozen, err)
	}
	var raw string
	if err := pool.QueryRow(ctx, "SELECT payload_contract_snapshot::text FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid", id).Scan(&raw); err != nil || strings.Contains(raw, original.credential) {
		t.Fatalf("snapshot leaks receiver credential or cannot be read: %v", err)
	}
	if len(raw) <= 4096 || !strings.Contains(raw, "1"+strings.Repeat("0", 300)) {
		t.Fatal("fixture did not exercise PostgreSQL's expanded numeric spelling")
	}
	makeDue(t, ctx, pool, id)
	retry, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || retry == nil {
		t.Fatalf("retry claim: %v", err)
	}
	changed := deliveryTarget{payloadContract: &deliveryPayloadContract{Format: "raw"}, authMode: "bearer", credential: "rotated"}
	frozen, err = store.freezeDeliveryContract(ctx, *retry, changed)
	if err != nil || frozen.Contract == nil || frozen.Contract.Format != "mapped" || frozen.AuthMode != "bearer" {
		t.Fatalf("retry changed pinned contract: %+v, %v", frozen, err)
	}
}

func TestGoRawPreviewMatchesStoredNumericJSON(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	payload := json.RawMessage(`{"value":1e2,"negative":-0,"fraction":0.1234567890123456789}`)
	key := sha256.Sum256([]byte(tenant.key))
	if _, _, err := store.accept(ctx, key, acceptance{Deliveries: []delivery{
		{tenant.endpoints[0], "test.numeric", payload},
	}}); err != nil {
		t.Fatal(err)
	}
	job, err := store.claimDelivery(ctx, destinationScope{tenant.project, tenant.endpoints[0]}, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	contract := deliveryPayloadContract{Format: "raw", FieldMap: map[string]json.RawMessage{}}
	request, err := signedDeliveryRequest(ctx, deliveryTarget{
		url: "https://example.com/webhook", secret: []byte("fixture-signing-key"), payloadContract: &contract,
	}, *job, time.Now())
	if err != nil {
		t.Fatal(err)
	}
	body, err := io.ReadAll(request.Body)
	if err != nil {
		t.Fatal(err)
	}
	handler := (api{previewAuthorization: func(context.Context, [32]byte, string) error { return nil }}).routes()
	req := httptest.NewRequest("POST", "/api/v1/delivery-preview/", strings.NewReader(
		`{"payload_format":"raw","field_map":{},"event_type":"test.numeric","payload":`+string(payload)+`}`,
	))
	req.Header.Set("Authorization", "Bearer whdr_"+strings.Repeat("a", 64))
	req.Header.Set("X-Hookstride-Project", tenant.project)
	res := httptest.NewRecorder()
	handler.ServeHTTP(res, req)
	var preview struct{ Body string }
	if err := json.Unmarshal(res.Body.Bytes(), &preview); err != nil || res.Code != 200 {
		t.Fatalf("Go preview rejected fixture: %d %s %v", res.Code, res.Body.String(), err)
	}
	if string(body) != `{"fraction":0.1234567890123456789,"negative":0,"value":100}` || string(body) != preview.Body {
		t.Fatalf("stored delivery %q differs from preview %q", body, preview.Body)
	}
}

func TestDeliveryContractRejectsOutOfRangeDecimalWithoutExpansion(t *testing.T) {
	for _, raw := range []string{`1e131072`, `1e-16384`, `1e9999999999999`, `1e-9999999999999`} {
		job := deliveryJob{payload: json.RawMessage(raw)}
		if _, err := renderDeliveryPayload(job, deliveryPayloadContract{Format: "raw"}); !errors.Is(err, errDeliveryPayloadContract) {
			t.Fatalf("out-of-range exponent accepted: %s, %v", raw, err)
		}
	}
	job := deliveryJob{payload: json.RawMessage(`1e131071`)}
	body, err := renderDeliveryPayload(job, deliveryPayloadContract{Format: "raw"})
	if err != nil || string(body) != "1e131071" {
		t.Fatalf("allowed large exponent expanded or changed: %q %v", body, err)
	}
}

func TestGoRawPreviewMatchesExpandedJSONBPayload(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	payload := json.RawMessage(`[1e131071,1e131071,1e131071,1e131071,1e131071]`)
	key := sha256.Sum256([]byte(tenant.key))
	if _, _, err := store.accept(ctx, key, acceptance{Deliveries: []delivery{
		{tenant.endpoints[0], "test.expanded", payload},
	}}); err != nil {
		t.Fatal(err)
	}
	job, err := store.claimDelivery(ctx, destinationScope{tenant.project, tenant.endpoints[0]}, deliveryLease)
	if err != nil || job == nil {
		t.Fatalf("claim: %v", err)
	}
	if len(job.payload) <= 2*maxPayload+deliveryPayloadHeadroom {
		t.Fatalf("expected PostgreSQL-expanded numeric spelling, got %d bytes", len(job.payload))
	}
	contract := deliveryPayloadContract{Format: "raw"}
	stored, err := renderDeliveryPayload(*job, contract)
	if err != nil || !bytes.Equal(stored, payload) {
		t.Fatalf("failed to render accepted compact payload: %d bytes, %v", len(stored), err)
	}
	preview, err := renderDeliveryPayload(deliveryJob{payload: payload}, contract)
	if err != nil || !bytes.Equal(stored, preview) {
		t.Fatalf("preview differs from stored payload: %q vs %q, %v", preview, stored, err)
	}
}

func TestReadCompactDeliveryPayloadEnforcesByteBudget(t *testing.T) {
	const budget = maxPayload + deliveryPayloadHeadroom
	exact := `{"x":"` + strings.Repeat("x", budget-len(`{"x":""}`)) + `"}`
	if _, err := readCompactDeliveryPayload([]byte(exact)); err != nil {
		t.Fatal(err)
	}
	over := strings.Replace(exact, `{"x":"`, `{"x":"x`, 1)
	for _, invalid := range []string{over, `[1]` + `[2]`, `{"x":1,`, `[1,2,`, `{"x":1]`} {
		if _, err := readCompactDeliveryPayload([]byte(invalid)); !errors.Is(err, errDeliveryPayloadContract) {
			t.Fatalf("invalid or oversized input of %d bytes accepted", len(invalid))
		}
	}
}
