package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/hex"
	"encoding/json"
	"hash"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

func testMAC(alg func() hash.Hash, secret, message string) string {
	mac := hmac.New(alg, []byte(secret))
	mac.Write([]byte(message))
	return hex.EncodeToString(mac.Sum(nil))
}

func TestInboundSignatures(t *testing.T) {
	now := time.Unix(2000000000, 0)
	body := "{ \"id\":42 }"
	stamp := strconv.FormatInt(now.Unix(), 10)
	for _, tc := range []struct{ provider, secret, header, sig string }{
		{"custom", "test-secret", "X-Webhook-Signature", "sha256=" + testMAC(sha256.New, "test-secret", stamp+"."+body)},
		{"github", "test-secret", "X-Hub-Signature-256", "sha256=" + testMAC(sha256.New, "test-secret", body)},
		{"stripe", "test-secret", "Stripe-Signature", "t=" + stamp + ",v1=" + testMAC(sha256.New, "test-secret", stamp+"."+body)},
		{"paystack", "legacy", "X-Paystack-Signature", testMAC(sha512.New, "legacy", body)},
		{"paystack", "whsec_test", "Paystack-Signature", "t=" + stamp + ",v1=whk_unit:" + testMAC(sha512.New, "whsec_test", stamp+"."+body)},
	} {
		h := http.Header{}
		h.Set(tc.header, tc.sig)
		h.Set("X-Webhook-Timestamp", stamp)
		if !inboundSignature(tc.provider, tc.secret, h, []byte(body), now) || inboundSignature(tc.provider, tc.secret, h, []byte(body+" "), now) {
			t.Fatal(tc.provider)
		}
		if tc.provider != "github" && tc.secret != "legacy" && inboundSignature(tc.provider, tc.secret, h, []byte(body), now.Add(301*time.Second)) {
			t.Fatal("stale signature accepted")
		}
		h.Add(tc.header, tc.sig)
		if inboundSignature(tc.provider, tc.secret, h, []byte(body), now) {
			t.Fatal("ambiguous signature accepted")
		}
	}
}

func TestInboundConcurrentDelivery(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 1)
	other := seedTenant(t, ctx, pool, 2)
	source := inboundSource{ID: owner.project, Project: owner.project, Provider: "custom", Secret: "test-inbound-secret", Routes: []inboundRoute{{Pattern: "booking.*", Destination: owner.endpoints[0], Reference: "a"}}}
	handler := api{sources: map[string]inboundSource{source.ID: source}, inbound: store}.routes()
	submit := func(body string, valid bool) (int, inboundResult) {
		req := httptest.NewRequest("POST", "/ingest/v1/"+source.ID+"/", strings.NewReader(body))
		stamp := strconv.FormatInt(time.Now().Unix(), 10)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Webhook-Timestamp", stamp)
		if valid {
			req.Header.Set("X-Webhook-Signature", "sha256="+testMAC(sha256.New, source.Secret, stamp+"."+body))
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		var res inboundResult
		_ = json.Unmarshal(w.Body.Bytes(), &res)
		return w.Code, res
	}
	const body = `{"sequence":1,"type":"booking.confirmed","id":"1","reference":"a"}`
	if code, _ := submit("malformed", false); code != 401 {
		t.Fatal(code)
	}
	cross := source
	cross.Routes = []inboundRoute{{Pattern: "*", Destination: other.endpoints[0]}}
	msg, err := parseInbound(cross, []byte(body))
	if err != nil {
		t.Fatal(err)
	}
	if _, err = store.acceptInbound(ctx, cross, msg); err != errDestination {
		t.Fatal("foreign destination accepted", err)
	}
	var wg sync.WaitGroup
	results := make(chan inboundResult, 6)
	for range 6 {
		wg.Go(func() {
			code, res := submit(body, true)
			if code != 200 || res.Routed != 1 {
				t.Errorf("intake %d %+v", code, res)
			}
			results <- res
		})
	}
	wg.Wait()
	close(results)
	first := 0
	id := ""
	for res := range results {
		if !res.Duplicate {
			first++
		}
		if id != "" && id != res.ID {
			t.Fatal("unstable receipt")
		}
		id = res.ID
	}
	if first != 1 {
		t.Fatal(first)
	}
	if code, _ := submit(strings.Replace(body, "booking.confirmed", "task.other", 1), true); code != 409 {
		t.Fatal(code)
	}
	if code, _ := submit(strings.Replace(body, `"1"`, `"2"`, 1), true); code != 429 {
		t.Fatal(code)
	}
	var eventID string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND source_id=$2", owner.project, source.ID).Scan(&eventID); err != nil {
		t.Fatal(err)
	}
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "outbound-test", eventID, owner.endpoints[0])
		w.WriteHeader(204)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{destinationScope{owner.project, owner.endpoints[0]}, receiver.URL, []byte("outbound-test")}, client: receiver.Client()}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, eventID, 1, 204, "delivered", "delivered")
	runClaim(t, ctx, worker, false)
}
