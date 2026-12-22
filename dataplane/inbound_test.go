package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"hash"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

type captureInboundAcceptor struct {
	message inboundMessage
}

func (c *captureInboundAcceptor) acceptInbound(_ context.Context, _ inboundSource, message inboundMessage) (inboundResult, error) {
	c.message = message
	return inboundResult{ID: "test-receipt", Type: message.Type}, nil
}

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

func TestFormEncodedInboundProviders(t *testing.T) {
	const formContentType = "application/x-www-form-urlencoded"
	twilioBody := []byte("Body=hello+there&MessageSid=SM123")
	twilio, err := parseInboundContent(inboundSource{Provider: "twilio"}, twilioBody, formContentType)
	if err != nil {
		t.Fatal(err)
	}
	if twilio.Type != "twilio.event" || twilio.Key != hex.EncodeToString(twilio.Fingerprint[:]) ||
		twilio.Fingerprint != sha256.Sum256(twilioBody) || !json.Valid(twilio.Body) {
		t.Fatalf("unexpected Twilio form message: %+v", twilio)
	}

	xmlPayload := `<notification><kind>subscription_charged_successfully</kind></notification>`
	braintreeBody := []byte(url.Values{
		"bt_signature": {"public-key|signature"},
		"bt_payload":   {base64.StdEncoding.EncodeToString([]byte(xmlPayload))},
	}.Encode())
	braintree, err := parseInboundContent(inboundSource{Provider: "braintree"}, braintreeBody, formContentType)
	if err != nil {
		t.Fatal(err)
	}
	var braintreeData map[string]string
	if err := json.Unmarshal(braintree.Body, &braintreeData); err != nil {
		t.Fatal(err)
	}
	if braintree.Type != "subscription_charged_successfully" ||
		braintree.Fingerprint != sha256.Sum256(braintreeBody) ||
		braintreeData["kind"] != braintree.Type || braintreeData["payload"] != xmlPayload {
		t.Fatalf("unexpected Braintree form message: %+v", braintree)
	}

	for _, provider := range []string{"twilio", "braintree"} {
		const secret = "test-provider-secret"
		handler := api{sources: map[string]inboundSource{
			"source": {Provider: provider, Secret: secret},
		}}.routes()
		formRequest := httptest.NewRequest(http.MethodPost, "/ingest/v1/source/", strings.NewReader("field=value"))
		formRequest.Header.Set("Content-Type", formContentType)
		formResponse := httptest.NewRecorder()
		handler.ServeHTTP(formResponse, formRequest)
		if formResponse.Code != http.StatusUnauthorized {
			t.Fatalf("%s form request should pass media-type check then fail authentication, got %d", provider, formResponse.Code)
		}

		jsonRequest := httptest.NewRequest(http.MethodPost, "/ingest/v1/source/", strings.NewReader(`{}`))
		jsonRequest.Header.Set("Content-Type", "application/json")
		jsonResponse := httptest.NewRecorder()
		handler.ServeHTTP(jsonResponse, jsonRequest)
		if jsonResponse.Code != http.StatusUnsupportedMediaType {
			t.Fatalf("%s JSON request should be rejected, got %d", provider, jsonResponse.Code)
		}

		accepted := &captureInboundAcceptor{}
		handler = api{sources: map[string]inboundSource{
			"source": {Provider: provider, Secret: secret},
		}, inbound: accepted}.routes()
		var validBody []byte
		validRequest := httptest.NewRequest(http.MethodPost, "/ingest/v1/source/", nil)
		switch provider {
		case "twilio":
			validBody = twilioBody
			signed := "https://example.com/ingest/v1/source/Bodyhello thereMessageSidSM123"
			mac := hmac.New(sha1.New, []byte(secret))
			_, _ = mac.Write([]byte(signed))
			validRequest.Header.Set("X-Twilio-Signature", base64.StdEncoding.EncodeToString(mac.Sum(nil)))
			validRequest.Header.Set("X-Forwarded-Proto", "https")
		case "braintree":
			xmlBody := `<notification><kind>subscription_charged_successfully</kind></notification>`
			encodedPayload := base64.StdEncoding.EncodeToString([]byte(xmlBody))
			keyHash := sha1.Sum([]byte(secret))
			mac := hmac.New(sha1.New, keyHash[:])
			_, _ = mac.Write([]byte(encodedPayload))
			validBody = []byte(url.Values{
				"bt_signature": {"public-key|" + hex.EncodeToString(mac.Sum(nil))},
				"bt_payload":   {encodedPayload},
			}.Encode())
		}
		validRequest.Body = io.NopCloser(strings.NewReader(string(validBody)))
		validRequest.Header.Set("Content-Type", formContentType)
		validResponse := httptest.NewRecorder()
		handler.ServeHTTP(validResponse, validRequest)
		if provider == "braintree" {
			if validResponse.Code != http.StatusUnauthorized || accepted.message.Type != "" {
				t.Fatal("Braintree must stay catalog-only even with a legacy signature")
			}
			continue
		}
		if validResponse.Code != http.StatusOK {
			t.Fatalf("%s signed form request failed: %d %s", provider, validResponse.Code, validResponse.Body.String())
		}
		if accepted.message.Type == "" || accepted.message.Fingerprint != sha256.Sum256(validBody) {
			t.Fatalf("%s signed form was not accepted as the original payload: %+v", provider, accepted.message)
		}
	}
}

func TestFilePilotIsPrivate(t *testing.T) {
	const source = "11111111-1111-1111-1111-111111111111"
	handler := api{
		sources:              map[string]inboundSource{source: {ID: source}},
		publicManagedIngress: true,
	}.routes()
	for _, tc := range []struct {
		path string
		code int
	}{
		{"/ingest/v1/" + source + "/", http.StatusUnsupportedMediaType},
		{"/go/ingest/v1/" + source + "/", http.StatusNotFound},
	} {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequest(http.MethodPost, tc.path, http.NoBody))
		if w.Code != tc.code || w.Header().Get("X-Hookstride-Managed-Ingress") != "" {
			t.Fatalf("%s: unexpected response %d", tc.path, w.Code)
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
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{owner.project, owner.endpoints[0]}, url: receiver.URL, secret: []byte("outbound-test")}, client: receiver.Client()}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, eventID, 1, 204, "delivered", "delivered")
	runClaim(t, ctx, worker, false)
}

func TestShopifyInboundUsesSignedBody(t *testing.T) {
	body := []byte(`{"id":875,"name":"#1001"}`)
	secret := "shopify-test-signing-secret"
	header := "X-Shopify-Hmac-Sha256"
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write(body)
	signature := base64.StdEncoding.EncodeToString(mac.Sum(nil))
	headers := make(http.Header)
	headers.Set(header, signature)
	headers.Set("X-Shopify-Topic", "orders/create")
	headers.Set("X-Shopify-Webhook-Id", "one")
	source := inboundSource{Provider: "shopify"}
	now := time.Now()
	if !inboundSignature(source.Provider, secret, headers, body, now) {
		t.Fatal("valid Shopify signature was rejected")
	}
	if inboundSignature(source.Provider, secret, headers, append(body, ' '), now) {
		t.Fatal("modified body was accepted")
	}
	digest := sha256.Sum256(body)
	message, err := parseInbound(source, body)
	if err != nil || message.Type != "shopify.event" || message.Key != hex.EncodeToString(digest[:]) {
		t.Fatalf("expected static event type and signed-body digest, got %+v (%v)", message, err)
	}
	headers.Add(header, signature)
	if inboundSignature(source.Provider, secret, headers, body, now) {
		t.Fatal("duplicate signature headers were accepted")
	}
}

func TestInboundReceiptAcceptanceTimestamp(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 1)
	source := inboundSource{ID: owner.project, Project: owner.project, Provider: "custom"}
	// Rehearse an old schema and writer in the disposable database. The
	// original accepted event predates timestamp tracking.
	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.inbound_receipts DROP COLUMN accepted_at"); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "DROP TABLE hookstride_data.inbound_volume_epoch"); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.inbound_receipts
		(project_id,source_id,external_id,fingerprint,routed)
		VALUES($1,$2,'historic',$3,0)`, owner.project, source.ID, make([]byte, 32)); err != nil {
		t.Fatal(err)
	}
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	var historic *time.Time
	if err := pool.QueryRow(ctx, `SELECT accepted_at FROM hookstride_data.inbound_receipts
		WHERE project_id=$1 AND source_id=$2 AND external_id='historic'`,
		owner.project, source.ID).Scan(&historic); err != nil || historic != nil {
		t.Fatalf("historic receipt was backfilled: %v %v", historic, err)
	}
	var started time.Time
	if err := pool.QueryRow(ctx, "SELECT started_at FROM hookstride_data.inbound_volume_epoch WHERE singleton").Scan(&started); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	msg, err := parseInbound(source, []byte(`{"id":"new","type":"booking.confirmed"}`))
	if err != nil {
		t.Fatal(err)
	}
	result, err := store.acceptInbound(ctx, source, msg)
	if err != nil || result.Duplicate || result.Routed != 0 {
		t.Fatalf("unrouted event was not accepted: %+v %v", result, err)
	}
	readTime := func() time.Time {
		t.Helper()
		var accepted time.Time
		if err := pool.QueryRow(ctx, `SELECT accepted_at FROM hookstride_data.inbound_receipts
			WHERE project_id=$1 AND source_id=$2 AND external_id=$3`,
			owner.project, source.ID, msg.Key).Scan(&accepted); err != nil {
			t.Fatal(err)
		}
		return accepted
	}
	accepted := readTime()
	if accepted.Before(started) {
		t.Fatalf("new receipt predates observation: %v < %v", accepted, started)
	}
	duplicate, err := store.acceptInbound(ctx, source, msg)
	if err != nil || !duplicate.Duplicate || duplicate.ID != result.ID || !readTime().Equal(accepted) {
		t.Fatalf("duplicate changed first acceptance: %+v %v", duplicate, err)
	}
	rejected, err := parseInbound(source, []byte(`{"id":"over-quota","type":"booking.confirmed"}`))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.acceptInbound(ctx, source, rejected); err != errQuota {
		t.Fatalf("expected quota rejection: %v", err)
	}
	var count int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.inbound_receipts
		WHERE project_id=$1 AND source_id=$2 AND accepted_at IS NOT NULL`,
		owner.project, source.ID).Scan(&count); err != nil || count != 1 {
		t.Fatalf("unexpected timestamped receipt count %d: %v", count, err)
	}
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	var restarted time.Time
	if err := pool.QueryRow(ctx, "SELECT started_at FROM hookstride_data.inbound_volume_epoch WHERE singleton").Scan(&restarted); err != nil || !restarted.Equal(started) {
		t.Fatalf("schema restart reset coverage epoch: %v %v", restarted, err)
	}
	if !readTime().Equal(accepted) {
		t.Fatal("schema restart changed receipt acceptance")
	}
	t.Run("scoped-history", testInboundReceiptEvidenceV2Scopes)
	t.Run("fanout-and-batch-history", testInboundReceiptEvidenceFanoutAndBatch)
	t.Run("held-history", testInboundReceiptEvidenceHeld)
}
