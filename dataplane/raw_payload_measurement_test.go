package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

type rawPayloadCaptureStore struct {
	ingressStore
	input acceptance
}

func (s *rawPayloadCaptureStore) accept(_ context.Context, _ [32]byte, input acceptance) ([]event, bool, error) {
	s.input = input
	events := make([]event, 0, len(input.Deliveries))
	for _, item := range input.Deliveries {
		events = append(events, event{ID: item.Endpoint, Endpoint: item.Endpoint, Type: item.Type, Status: "pending"})
	}
	return events, false, nil
}

func TestRawPayloadUnitBoundaries(t *testing.T) {
	for _, c := range []struct {
		size int
		want int64
		ok   bool
	}{
		{0, 0, false}, {1, 1, true}, {65536, 1, true}, {65537, 2, true},
		{131072, 2, true}, {131073, 3, true}, {196608, 3, true}, {196609, 4, true},
		{262144, 4, true}, {262145, 0, false},
	} {
		m := measureRawPayload(make([]byte, c.size), rawOutboundJSON)
		got, ok := m.proposedPayloadUnits()
		if got != c.want || ok != c.ok {
			t.Fatalf("size %d: got %d,%t want %d,%t", c.size, got, ok, c.want, c.ok)
		}
	}
	for _, origin := range []rawPayloadOrigin{0, rawObservedWire, rawInboundFormWire, rawExtractedCallbackJSON, rawPartialInboundJSON, rawPartialInboundBatchRecord} {
		if _, ok := measureRawPayload([]byte("abc"), origin).proposedPayloadUnits(); ok {
			t.Fatalf("unverified origin %d became a payable count", origin)
		}
	}
}

func TestRawPayloadOutboundCaptureBeforeCanonicalization(t *testing.T) {
	const first = "10000000-0000-4000-8000-000000000001"
	const second = "10000000-0000-4000-8000-000000000002"
	store := &rawPayloadCaptureStore{}
	a := api{writes: store}
	raw := `{"n":1` + strings.Repeat(" ", 65537-len(`{"n":1}`)) + "}"
	send := func(body string, fanout bool) int {
		r := httptest.NewRequest(http.MethodPost, "/api/v2/events/", strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer whrk_synthetic")
		r.Header.Set("Idempotency-Key", "same-normalized-data")
		w := httptest.NewRecorder()
		if fanout {
			a.acceptFanout(w, r)
		} else {
			a.acceptSingle(w, r)
		}
		return w.Code
	}
	fanout := func(payload string) string {
		return fmt.Sprintf(`{"deliveries":[{"endpoint":"%s","event_type":"test","payload":%s},{"endpoint":"%s","event_type":"test","payload":{}}]}`, second, payload, first)
	}
	if code := send(fanout(raw), true); code != http.StatusCreated {
		t.Fatalf("fanout returned %d", code)
	}
	if len(store.input.rawPayloadSizes) != 2 || store.input.rawPayloadSizes[second].bytes != 65537 ||
		store.input.rawPayloadSizes[first].bytes != 2 || store.input.Deliveries[0].Endpoint != first ||
		string(store.input.Deliveries[1].Payload) != `{"n":1}` {
		t.Fatal("original payload size did not follow its destination after normalization")
	}
	fingerprint := store.input.Fingerprint
	if code := send(fanout(`{"n":1}`), true); code != http.StatusCreated || store.input.Fingerprint != fingerprint {
		t.Fatal("canonical identity changed with wire spelling")
	}
	// The old canonical-size acceptance behavior remains unchanged. New
	// versioned billing must independently refuse this over-limit raw count.
	oversize := `{"n":1` + strings.Repeat(" ", 262145-len(`{"n":1}`)) + "}"
	if code := send(fmt.Sprintf(`{"endpoint":"%s","event_type":"test","payload":%s}`, first, oversize), false); code != http.StatusCreated {
		t.Fatalf("legacy canonical acceptance changed: %d", code)
	}
	if _, ok := store.input.rawPayloadSizes[first].proposedPayloadUnits(); ok {
		t.Fatal("oversized original data got a versioned unit count")
	}
}

func TestRawPayloadInboundSignatureAndFormCapture(t *testing.T) {
	body := `{"id":"event-x","type":"fixture", "n":1}`
	store := &captureInboundAcceptor{}
	a := api{sources: map[string]inboundSource{"fixture": {Provider: "custom", Secret: "synthetic-secret"}}, inbound: store}
	stamp := strconv.FormatInt(time.Now().Unix(), 10)
	r := httptest.NewRequest(http.MethodPost, "/ingest/v1/fixture/", strings.NewReader(body))
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("X-Webhook-Timestamp", stamp)
	r.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, "synthetic-secret", stamp+"."+body))
	w := httptest.NewRecorder()
	a.routes().ServeHTTP(w, r)
	if w.Code != http.StatusOK || store.message.rawPayloadSize != measureRawPayload([]byte(body), rawInboundJSON) ||
		store.message.wirePayloadSize != measureRawPayload([]byte(body), rawObservedWire) ||
		store.message.Fingerprint != sha256.Sum256([]byte(body)) {
		t.Fatalf("signed inbound metadata mismatch: %d", w.Code)
	}
	form := []byte("Body=hello+there&MessageSid=SM123")
	msg, err := parseInboundContent(inboundSource{Provider: "twilio"}, form, "application/x-www-form-urlencoded")
	if err != nil || msg.rawPayloadSize != measureRawPayload(form, rawInboundFormWire) ||
		msg.Fingerprint != sha256.Sum256(form) || string(msg.Body) == string(form) {
		t.Fatal("form conversion lost original wire measurement or canonical identity")
	}
	if _, ok := msg.rawPayloadSize.proposedPayloadUnits(); ok {
		t.Fatal("form transport count silently acquired authority")
	}
}

func TestRawPayloadDistinctInboundBatchRecords(t *testing.T) {
	a := `{"id":"EV1","resource_type":"payments","action":"created"}`
	b := `{"id":"EV2", "resource_type":"payments","action":"confirmed"}`
	raw := []byte(`{"events":[` + a + "," + b + "]}")
	messages, err := parseInboundBatch(inboundSource{Provider: "gocardless"}, raw)
	if err != nil || len(messages) != 2 {
		t.Fatalf("parse batch: %v", err)
	}
	for i, want := range []string{a, b} {
		if messages[i].rawPayloadSize != measureRawPayload([]byte(want), rawInboundBatchRecord) ||
			messages[i].wirePayloadSize.bytes != 0 || len(messages[i].Destinations) != 0 {
			t.Fatal("a distinct notification was measured as the whole envelope or routing fanout")
		}
	}
}

func TestRawPayloadVerifierProvenance(t *testing.T) {
	for _, provider := range []string{"custom", "stripe", "github", "paystack", "gocardless", "hubspot", "standard_webhooks"} {
		for _, batch := range []bool{false, true} {
			m := measureRawPayload([]byte(`{"id":"fixture"}`), inboundRawPayloadOrigin(provider, "application/json", batch))
			if _, ok := m.proposedPayloadUnits(); !ok {
				t.Fatalf("audited full-body scheme %s was not classified", provider)
			}
		}
	}
	// These verifiers authenticate something other than a strong binding to
	// the entire raw body. Their existing source acceptance stays untouched.
	for _, provider := range []string{"dropbox_sign", "mercadopago", "mailgun", "figma", "monday", "paypal", "twilio", "braintree", "okta", "postmark", "unknown"} {
		for _, batch := range []bool{false, true} {
			m := measureRawPayload([]byte(`{"id":"fixture"}`), inboundRawPayloadOrigin(provider, "application/json", batch))
			if _, ok := m.proposedPayloadUnits(); ok {
				t.Fatalf("partial/unknown verifier %s got a payable count", provider)
			}
		}
	}
}
