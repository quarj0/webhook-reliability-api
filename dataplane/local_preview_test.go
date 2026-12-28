package main

import (
	"crypto/sha256"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestPreviewAfterVerifiedAdmission(t *testing.T) {
	h := &previewHub{}
	now := time.Now()
	src := inboundSource{ID: "source", Project: "tenant", Provider: "custom", Secret: "test-secret"}
	c := previewRequest{Project: src.Project, Source: src.ID, Session: "session", Action: "start", Expires: now.Unix() + 600}
	h.command(c, now)
	handler := api{previews: h, sources: map[string]inboundSource{src.ID: src}, inbound: &captureInboundAcceptor{}}.routes()
	const body = `{"type":"booking.confirmed","id":"1","reference":"a"}`
	for _, valid := range []bool{false, true} {
		req := httptest.NewRequest("POST", "/ingest/v1/source/", strings.NewReader(body))
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Webhook-Timestamp", stamp)
		if valid {
			req.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, src.Secret, stamp+"."+body))
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		if !valid && (w.Code != 401 || h.bytes != 0) {
			t.Fatal("unverified event forwarded")
		}
		if valid && (w.Code != 200 || h.bytes == 0) {
			t.Fatalf("missing event %d", w.Code)
		}
	}
	m := inboundMessage{Body: []byte(body)}
	h.offer(src, m, inboundResult{ID: "duplicate", Duplicate: true}, now)
	h.offer(src, m, inboundResult{ID: "held", Status: heldCreditStatus}, now)
	h.offer(src, m, inboundResult{ID: "old"}, now.Add(-time.Hour))
	h.offer(inboundSource{Project: "other", ID: src.ID}, m, inboundResult{ID: "other"}, now)
	c.Action = "poll"
	_, res := h.command(c, now)
	items := res.(map[string]any)["events"].([]previewItem)
	if len(items) != 1 || items[0].Attempt != 1 || !strings.Contains(string(items[0].Event), "booking.confirmed") {
		t.Fatal(items)
	}
	_, res = h.command(c, now.Add(time.Second))
	if len(res.(map[string]any)["events"].([]previewItem)) != 0 {
		t.Fatal("early redelivery")
	}
	_, res = h.command(c, now.Add(time.Minute))
	if res.(map[string]any)["events"].([]previewItem)[0].Attempt != 2 {
		t.Fatal("missing retry")
	}
	c.Action = "ack"
	c.Message = items[0].ID
	for i := 0; i < 2; i++ {
		if code, _ := h.command(c, now.Add(time.Minute)); code != 200 || h.bytes != 0 {
			t.Fatal("ack failed")
		}
	}
	c.Action = "poll"
	if code, _ := h.command(c, now.Add(4*time.Minute)); code != 410 {
		t.Fatal("idle session survived")
	}
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, httptest.NewRequest("POST", "/internal/v2/local-preview/", strings.NewReader("{}")))
	if w.Code < 400 {
		t.Fatal("unsigned command accepted")
	}
}
