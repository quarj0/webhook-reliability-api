package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
	"time"
)

func TestNewVendorSignedJSONCallbacks(t *testing.T) {
	const sourceID = "00000000-0000-0000-0000-000000000121"
	const endpointID = "00000000-0000-0000-0000-000000000122"
	const secret = "disposable-provider-fixture"
	for _, tc := range []struct {
		provider, header, body, event string
	}{
		{"gitbucket", "X-Hub-Signature-256", `{"ref":"refs/heads/main","repository":{"name":"fixture"}}`, "gitbucket.event"},
		{"medusa_cloud", "X-Medusa-Signature", `{"id":"whev_fixture","type":"deployment.created","data":{},"created_at":"2026-12-20T07:55:00Z"}`, "deployment.created"},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			receiver := &captureDropboxIntake{}
			src := inboundSource{ID: sourceID, Provider: tc.provider, Secret: secret,
				Routes: []inboundRoute{{Pattern: tc.event, Destination: endpointID}}}
			handler := (api{
				sources: map[string]inboundSource{sourceID: src},
				inbound: receiver,
			}).routes()
			if validManagedProvider(src, true) {
				t.Fatal("fixture acceptance must not turn on managed provisioning")
			}
			send := func(key string, stamp int64, tamper bool) int {
				body := []byte(tc.body)
				h := hmac.New(sha256.New, []byte(key))
				prefix := "sha256="
				if tc.provider == "medusa_cloud" {
					unix := strconv.FormatInt(stamp, 10)
					fmt.Fprintf(h, "%s.", unix)
					prefix = "t=" + unix + ",v1="
				}
				h.Write(body)
				if tamper {
					body = append(body, ' ')
				}
				req := httptest.NewRequest(http.MethodPost, "/ingest/v1/"+sourceID+"/", bytes.NewReader(body))
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set(tc.header, prefix+hex.EncodeToString(h.Sum(nil)))
				rr := httptest.NewRecorder()
				handler.ServeHTTP(rr, req)
				return rr.Code
			}
			now := time.Now().Unix()
			if status := send("different-fixture-secret", now, false); status != 401 || receiver.calls != 0 {
				t.Fatalf("wrong test secret reached intake: %d", status)
			}
			if status := send(secret, now, true); status != 401 || receiver.calls != 0 {
				t.Fatalf("tampered signed body reached intake: %d", status)
			}
			if tc.provider == "medusa_cloud" {
				if status := send(secret, now-301, false); status != 401 || receiver.calls != 0 {
					t.Fatalf("stale Medusa request reached intake: %d", status)
				}
			}
			if status := send(secret, now, false); status != 200 || receiver.calls != 1 ||
				receiver.msg.Type != tc.event || string(receiver.msg.Body) != tc.body ||
				len(receiver.msg.Destinations) != 1 || receiver.msg.Destinations[0] != endpointID {
				t.Fatalf("signed fixture not routed unchanged: %d", status)
			}
			key := receiver.msg.Key
			if status := send(secret, now, false); status != 200 || key == "" || receiver.msg.Key != key {
				t.Fatalf("retry lost original identity: %d", status)
			}
		})
	}
}
