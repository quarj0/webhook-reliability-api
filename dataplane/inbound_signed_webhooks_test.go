package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

const providerTestKey = "0123456789abcdef0123456789abcdef"
const resendTestBody = `{"type":"email.delivered","data":{"email_id":"email_test_only"},"id":"not-the-dedup-key"}`

func providerTestSecret() string {
	return "whsec_" + base64.StdEncoding.EncodeToString([]byte(providerTestKey))
}

func signTestWebhook(fields signedWebhookHeaders, id, stamp, body string) http.Header {
	out := make(http.Header)
	mac := hmac.New(sha256.New, []byte(providerTestKey))
	fmt.Fprintf(mac, "%s.%s.%s", id, stamp, body)
	out.Set(fields.id, id)
	out.Set(fields.timestamp, stamp)
	out.Set(fields.signature, "v1,"+base64.StdEncoding.EncodeToString(mac.Sum(nil)))
	return out
}

func TestSignedWebhookVerifier(t *testing.T) {
	now := time.Unix(2000000000, 0)
	for _, family := range []signedWebhookHeaders{svixHeaders, standardWebhookHeaders} {
		t.Run(family.id, func(t *testing.T) {
			const id = "msg_test_only"
			stamp := strconv.FormatInt(now.Unix(), 10)
			valid := signTestWebhook(family, id, stamp, resendTestBody)
			valid.Set(family.signature, "v1,invalid "+valid.Get(family.signature))
			if received, ok := verifySignedWebhook(providerTestSecret(), family, valid, []byte(resendTestBody), now); !ok || received != id {
				t.Fatal("valid signed message rejected")
			}
			cases := map[string]func(http.Header){
				"id changed":           func(h http.Header) { h.Set(family.id, "msg_other") },
				"stamp changed":        func(h http.Header) { h.Set(family.timestamp, "2000000001") },
				"duplicate id":         func(h http.Header) { h.Add(family.id, id) },
				"duplicate timestamp":  func(h http.Header) { h.Add(family.timestamp, stamp) },
				"duplicate signatures": func(h http.Header) { h.Add(family.signature, h.Get(family.signature)) },
				"wrong version":        func(h http.Header) { h.Set(family.signature, strings.ReplaceAll(h.Get(family.signature), "v1,", "v2,")) },
			}
			for name, modify := range cases {
				t.Run(name, func(t *testing.T) {
					h := valid.Clone()
					modify(h)
					if _, ok := verifySignedWebhook(providerTestSecret(), family, h, []byte(resendTestBody), now); ok {
						t.Fatal("invalid signature accepted")
					}
				})
			}
			for _, when := range []time.Time{now.Add(301 * time.Second), now.Add(-301 * time.Second)} {
				if _, ok := verifySignedWebhook(providerTestSecret(), family, valid, []byte(resendTestBody), when); ok {
					t.Fatal("stale or future request accepted")
				}
			}
			if _, ok := verifySignedWebhook(providerTestSecret(), family, valid, []byte(resendTestBody+" "), now); ok {
				t.Fatal("modified body accepted")
			}
			if _, ok := verifySignedWebhook("whsec_invalid", family, valid, []byte(resendTestBody), now); ok {
				t.Fatal("invalid secret accepted")
			}
			wrong := svixHeaders
			if family == svixHeaders {
				wrong = standardWebhookHeaders
			}
			if _, ok := verifySignedWebhook(providerTestSecret(), wrong, valid, []byte(resendTestBody), now); ok {
				t.Fatal("wrong header family accepted")
			}
		})
	}
}

type testSignedWebhookAcceptor func(inboundMessage) (inboundResult, error)

func (a testSignedWebhookAcceptor) acceptInbound(_ context.Context, _ inboundSource, msg inboundMessage) (inboundResult, error) {
	return a(msg)
}

func TestResendInboundUsesAuthenticatedMessageIDAndType(t *testing.T) {
	const sourceID = "11111111-1111-1111-1111-111111111111"
	const destination = "22222222-2222-2222-2222-222222222222"
	const id = "msg_test_only"
	source := inboundSource{ID: sourceID, Provider: "resend", Secret: providerTestSecret(), Routes: []inboundRoute{{Pattern: "email.delivered", Destination: destination}}}
	calls := 0
	store := testSignedWebhookAcceptor(func(msg inboundMessage) (inboundResult, error) {
		calls++
		if msg.Key != id || msg.Type != "email.delivered" || len(msg.Destinations) != 1 || msg.Destinations[0] != destination || string(msg.Body) != resendTestBody {
			t.Fatalf("unexpected signed event: %+v", msg)
		}
		return inboundResult{ID: "receipt", Type: msg.Type, Routed: 1, Duplicate: calls > 1}, nil
	})
	handler := api{sources: map[string]inboundSource{sourceID: source}, inbound: store}.routes()
	stamp := strconv.FormatInt(time.Now().Unix(), 10)
	send := func(body, signedBody string, expected int) {
		req := httptest.NewRequest("POST", "/ingest/v1/"+sourceID+"/", strings.NewReader(body))
		req.Header = signTestWebhook(svixHeaders, id, stamp, signedBody)
		req.Header.Set("Content-Type", "application/json")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("got %d, expected %d", w.Code, expected)
		}
	}
	send(resendTestBody, resendTestBody, 200)
	send(resendTestBody, resendTestBody, 200)
	send(resendTestBody+" ", resendTestBody, 401)
	const invalid = `{"event_type":"email.delivered"}`
	send(invalid, invalid, 400)
	if calls != 2 {
		t.Fatalf("unexpected admission count %d", calls)
	}
}
