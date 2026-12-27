package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestInboundRecognizesDocumentedSingleEventShapes(t *testing.T) {
	const target = "00000000-0000-0000-0000-000000000123"
	for _, tc := range []struct{ provider, body, want string }{
		{"razorpay", `{"entity":"event","event":"payment.captured","payload":{"payment":{"entity":{"id":"pay_fixture"}}}}`, "payment.captured"},
		{"monnify", `{"eventType":"SUCCESSFUL_TRANSACTION","eventData":{"transactionReference":"fixture"}}`, "SUCCESSFUL_TRANSACTION"},
		{"telnyx", `{"type":"legacy","data":{"id":"fixture","event_type":"message.sent"}}`, "message.sent"},
		{"grafana", `{"status":"firing","alerts":[]}`, "firing"},
		{"cal_com", `{"triggerEvent":"BOOKING_CREATED","payload":{"id":1}}`, "BOOKING_CREATED"},
		{"cloudinary", `{"notification_type":"upload","public_id":"fixture"}`, "upload"},
		{"mailgun", `{"event-data":{"event":"delivered"}}`, "delivered"},
		{"postmark", `{"RecordType":"Delivery","MessageID":"fixture"}`, "Delivery"},
		{"dropbox_sign", `{"event":{"event_type":"signature_request_sent"}}`, "signature_request_sent"},
		{"linear", `{"type":"Issue","action":"create"}`, "Issue"},
		{"paystack", `{"event":"charge.success","type":"not-routed"}`, "charge.success"},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			original := []byte(tc.body)
			source := inboundSource{Provider: tc.provider, Routes: []inboundRoute{{Pattern: tc.want, Destination: target}}}
			message, err := parseInbound(source, original)
			if err != nil || message.Type != tc.want || len(message.Destinations) != 1 ||
				message.Destinations[0] != target || string(message.Body) != tc.body {
				t.Fatalf("event was not routed unchanged: %v", err)
			}
		})
	}
}

func TestDocumentedSingleEventShapesRemainCatalogOnlyForManagedSetup(t *testing.T) {
	for _, provider := range []string{"razorpay", "monnify", "telnyx", "grafana", "cloudinary", "mailgun", "postmark", "dropbox_sign"} {
		if validManagedProvider(inboundSource{Provider: provider, Routes: []inboundRoute{{Pattern: "*"}}}, true) {
			t.Fatalf("%s was promoted from catalog metadata to live setup", provider)
		}
	}
}

type captureDropboxIntake struct {
	calls int
	msg   inboundMessage
}

func (c *captureDropboxIntake) acceptInbound(
	_ context.Context, _ inboundSource, msg inboundMessage,
) (inboundResult, error) {
	c.calls++
	c.msg = msg
	return inboundResult{Type: msg.Type, Routed: len(msg.Destinations)}, nil
}

func TestDropboxSignSignedMultipartCallback(t *testing.T) {
	const id = "00000000-0000-0000-0000-000000000123"
	const destination = "00000000-0000-0000-0000-000000000124"
	const secret = "fixture-dropbox-callback-secret"
	const stamp = "1766150000"
	const event = "signature_request_sent"
	intake := &captureDropboxIntake{}
	var lastWireBytes, lastNotificationBytes int
	handler := (api{
		sources: map[string]inboundSource{id: {
			ID: id, Provider: "dropbox_sign", Secret: secret,
			Routes: []inboundRoute{{Pattern: event, Destination: destination}},
		}},
		inbound: intake,
	}).routes()
	send := func(key string, duplicatePart bool) *httptest.ResponseRecorder {
		t.Helper()
		mac := hmac.New(sha256.New, []byte(key))
		mac.Write([]byte(stamp + event))
		json := fmt.Sprintf(`{"event":{"event_time":"%s","event_type":"%s","event_hash":"%s"}}`,
			stamp, event, hex.EncodeToString(mac.Sum(nil)))
		var body bytes.Buffer
		form := multipart.NewWriter(&body)
		if err := form.WriteField("json", json); err != nil {
			t.Fatal(err)
		}
		if duplicatePart {
			if err := form.WriteField("json", json); err != nil {
				t.Fatal(err)
			}
		}
		if err := form.Close(); err != nil {
			t.Fatal(err)
		}
		lastWireBytes, lastNotificationBytes = body.Len(), len(json)
		req := httptest.NewRequest(http.MethodPost, "/ingest/v1/"+id+"/", &body)
		req.Header.Set("Content-Type", form.FormDataContentType())
		rr := httptest.NewRecorder()
		handler.ServeHTTP(rr, req)
		return rr
	}
	if r := send(secret, true); r.Code != 400 || intake.calls != 0 {
		t.Fatalf("ambiguous multipart callback was not rejected: %d", r.Code)
	}
	if r := send("different-fixture-secret", false); r.Code != 401 || intake.calls != 0 {
		t.Fatalf("invalid fixture credential was not rejected: %d", r.Code)
	}
	if r := send(secret, false); r.Code != 200 || r.Body.String() != "Hello API Event Received" ||
		intake.calls != 1 || intake.msg.Type != event || len(intake.msg.Destinations) != 1 ||
		intake.msg.Destinations[0] != destination {
		t.Fatalf("signed Dropbox callback was not acknowledged and routed: %d", r.Code)
	}
	if intake.msg.rawPayloadSize != (rawPayloadMeasurement{bytes: lastNotificationBytes, origin: rawExtractedCallbackJSON}) ||
		intake.msg.wirePayloadSize != (rawPayloadMeasurement{bytes: lastWireBytes, origin: rawObservedWire}) ||
		lastWireBytes <= lastNotificationBytes {
		t.Fatal("multipart wrapper was conflated with extracted notification")
	}
	if _, ok := intake.msg.rawPayloadSize.proposedPayloadUnits(); ok {
		t.Fatal("extracted callback acquired payable authority without a provider policy")
	}
	// The very same event-hash signature accepts direct JSON too. Arbitrary
	// additional raw bytes are not authenticated by that hash in either shape.
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(stamp + event))
	direct := fmt.Sprintf(`{"event":{"event_time":"%s","event_type":"%s","event_hash":"%s"},"unsigned":"fixture"}`,
		stamp, event, hex.EncodeToString(mac.Sum(nil)))
	req := httptest.NewRequest(http.MethodPost, "/ingest/v1/"+id+"/", bytes.NewBufferString(direct))
	req.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, req)
	if w.Code != 200 || intake.calls != 2 ||
		intake.msg.rawPayloadSize != measureRawPayload([]byte(direct), rawPartialInboundJSON) {
		t.Fatalf("valid direct callback provenance mismatch: %d", w.Code)
	}
	if _, ok := intake.msg.rawPayloadSize.proposedPayloadUnits(); ok {
		t.Fatal("direct partial-field callback acquired payable authority")
	}
}
