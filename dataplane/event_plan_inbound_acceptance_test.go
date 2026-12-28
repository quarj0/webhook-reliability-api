package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestVersionedInboundRestrictedHTTPS(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_TEST_DSN")
	if dsn == "" {
		t.Skip("requires disposable source/target PostgreSQL authority")
	}
	mode := os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_MODE")
	customMode := strings.HasPrefix(mode, "custom")
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
		cfg.ConnConfig.User != "event_plan_inbound_fixture" ||
		(!customMode && !strings.HasPrefix(cfg.ConnConfig.Database, "test_hookstride_ci")) ||
		(customMode && cfg.ConnConfig.Database != "test_hookstride_source_test") ||
		os.Getenv("RUNNER_ENVIRONMENT") != "github-hosted" {
		t.Fatal("requires exact disposable restricted source role")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	db, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal("restricted inbound connection unavailable")
	}
	defer db.Close()
	provider := strings.TrimPrefix(mode, "provider-")
	if !strings.HasPrefix(mode, "provider-") {
		provider = "custom"
	}
	source, foreign, foreignDestination := os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_SOURCE"),
		os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_SOURCE"),
		os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_FOREIGN_DESTINATION")
	for _, id := range []string{source, foreign, foreignDestination} {
		if !uuidPattern.MatchString(id) {
			t.Fatal("invalid isolated inbound source")
		}
	}
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte("b"), 32))
	managed, err := newEventPlanManagedInbound(db, key)
	if err != nil {
		t.Fatal("isolated encrypted source reader unavailable")
	}
	if provider == "gitbucket" && !strings.Contains(
		","+managed.nativeSetupHeader()+",", ","+provider+",",
	) {
		t.Fatal("exact current verified provider unavailable")
	}
	server := httptest.NewTLSServer((api{
		managedSources: managed, publicManagedIngress: true, publicV2API: true,
		inbound: eventPlanInboundStore{db: db},
	}).routes())
	defer server.Close()
	client := server.Client()
	client.Timeout = 12 * time.Second
	const secret = "synthetic-versioned-custom-source-secret"
	sequence:=0
	send := func(id, body string, valid bool, expected int) []byte {
		t.Helper()
		req, err := http.NewRequestWithContext(ctx, http.MethodPost,
			server.URL+"/ingest/v2/"+id+"/", strings.NewReader(body))
		if err != nil {
			t.Fatal("cannot build fixture request")
		}
		timestamp := strconv.FormatInt(time.Now().Unix(), 10)
		sequence++
		req.Header.Set("Content-Type", "application/json")
		switch provider {
		case "shopify", "checkout", "sumsub", "gitbucket", "github", "lemon_squeezy", "gocardless":
			mac := hmac.New(sha256.New, []byte(secret))
			mac.Write([]byte(body))
			if !valid {
				mac.Reset()
				mac.Write([]byte("wrong-body"))
			}
			switch provider {
			case "shopify":
				req.Header.Set("X-Shopify-Hmac-Sha256", base64.StdEncoding.EncodeToString(mac.Sum(nil)))
				req.Header.Set("X-Shopify-Topic", "unsigned.topic."+strconv.Itoa(sequence))
				req.Header.Set("X-Shopify-Webhook-Id", "unsigned-delivery-id-"+strconv.Itoa(sequence))
			case "checkout":
				req.Header.Set("Cko-Signature", hex.EncodeToString(mac.Sum(nil)))
			case "sumsub":
				req.Header.Set("X-Payload-Digest", hex.EncodeToString(mac.Sum(nil)))
				req.Header.Set("X-Payload-Digest-Alg", "HMAC_SHA256_HEX")
			case "gitbucket", "github":
				req.Header.Set("X-Hub-Signature-256", "sha256="+hex.EncodeToString(mac.Sum(nil)))
				req.Header.Set("X-Github-Event", "unsigned.topic."+strconv.Itoa(sequence))
			case "lemon_squeezy":
				req.Header.Set("X-Signature", hex.EncodeToString(mac.Sum(nil)))
			case "gocardless":
				req.Header.Set("Webhook-Signature",hex.EncodeToString(mac.Sum(nil)))
			}
		case "paystack", "monnify":
			mac := hmac.New(sha512.New, []byte(secret))
			if valid { mac.Write([]byte(body)) } else { mac.Write([]byte("wrong-body")) }
			header := "X-Paystack-Signature"
			if provider == "monnify" { header = "monnify-signature" }
			req.Header.Set(header, hex.EncodeToString(mac.Sum(nil)))
		case "hubspot":
			timestamp := strconv.FormatInt(time.Now().UnixMilli(),10)
			mac := hmac.New(sha256.New, []byte(secret))
			if valid { mac.Write([]byte(http.MethodPost+req.URL.String()+body+timestamp)) } else { mac.Write([]byte("wrong-body")) }
			req.Header.Set("X-HubSpot-Request-Timestamp",timestamp)
			req.Header.Set("X-HubSpot-Signature-v3",base64.StdEncoding.EncodeToString(mac.Sum(nil)))
		case "stripe":
			mac := hmac.New(sha256.New, []byte(secret))
			if valid { mac.Write([]byte(timestamp+"."+body)) } else { mac.Write([]byte("wrong-body")) }
			req.Header.Set("Stripe-Signature", "t="+timestamp+",v1="+hex.EncodeToString(mac.Sum(nil)))
		case "standard_webhooks", "resend":
			var data map[string]json.RawMessage
			if json.Unmarshal([]byte(body), &data) != nil {
				t.Fatal("invalid fixture body")
			}
			var id string
			if json.Unmarshal(data["id"], &id) != nil || id == "" {
				t.Fatal("missing synthetic signed header ID")
			}
			id="header-"+id // signed header deliberately differs from JSON id
			mac := hmac.New(sha256.New, bytes.Repeat([]byte("c"),32))
			mac.Write([]byte(id+"."+timestamp+"."+body))
			if !valid {
				mac.Reset()
				mac.Write([]byte("wrong-body"))
			}
			prefix := "Webhook"
			if provider == "resend" { prefix = "Svix" }
			req.Header.Set(prefix+"-Id", id)
			req.Header.Set(prefix+"-Timestamp", timestamp)
			req.Header.Set(prefix+"-Signature", "v1,"+base64.StdEncoding.EncodeToString(mac.Sum(nil)))
		default:
			mac := hmac.New(sha256.New, []byte(secret))
			mac.Write([]byte(timestamp + "." + body))
			signature := "sha256=" + hex.EncodeToString(mac.Sum(nil))
			if !valid {
				signature = "sha256=" + strings.Repeat("0", 64)
			}
			req.Header.Set("X-Webhook-Timestamp", timestamp)
			req.Header.Set("X-Webhook-Signature", signature)
		}
		response, err := client.Do(req)
		if err != nil {
			t.Fatal("restricted inbound HTTPS unavailable")
		}
		defer response.Body.Close()
		data, err := io.ReadAll(io.LimitReader(response.Body, 1<<20))
		if err != nil || response.StatusCode != expected {
			t.Fatalf("restricted inbound expected %d got %d", expected, response.StatusCode)
		}
		return data
	}
	parse := func(data []byte, routed int, duplicate bool) inboundResult {
		t.Helper()
		var receipt inboundResult
		if json.Unmarshal(data, &receipt) != nil || !uuidPattern.MatchString(receipt.ID) ||
			receipt.Routed != routed || receipt.Duplicate != duplicate {
			t.Fatal("invalid inbound receipt")
		}
		return receipt
	}
	if mode == "paid-atomic" {
		prefix := `{"id":"paid-atomic-one","type":"fixture.fanout","n":`
		body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
		send(source, body, false, 401)
		send(foreign, body, true, 404)
		first := parse(send(source, body, true, 200), 1, false)
		if parse(send(source, body, true, 200), 1, true).ID != first.ID {
			t.Fatal("atomic paid notification duplicate changed")
		}
		zero := `{"id":"paid-atomic-zero","type":"fixture.unmatched"}`
		receipt := parse(send(source, zero, true, 200), 0, false)
		if parse(send(source, zero, true, 200), 0, true).ID != receipt.ID {
			t.Fatal("atomic paid zero-route notification duplicate changed")
		}
		return
	}
	if mode == "publisher-one" {
		prefix := `{"id":"published-one","type":"fixture.fanout","n":`
		body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
		send(source, body, false, 401)
		send(foreign, body, true, 404)
		first := parse(send(source, body, true, 200), 1, false)
		if parse(send(source, body, true, 200), 1, true).ID != first.ID {
			t.Fatal("published source duplicate changed")
		}
		// Exhaust the remaining three grandfathered event-v1 units, then
		// verify a newly metered raw-body notification under the new pack.
		for index := 0; index < 4; index++ {
			prefix := `{"id":"published-` + strconv.Itoa(index) + `","type":"fixture.fanout","n":`
			body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
			parse(send(source, body, true, 200), 1, false)
		}
		return
	}
	if provider=="gocardless" || provider=="hubspot" {
		record := func(id, event, n string, attempt int) string {
			if provider=="gocardless" {
				return `{"id":"`+id+`","resource_type":"fixture","action":"`+event+`","n":`+n+`}`
			}
			return `{"eventId":7,"source":"`+id+`","subscriptionType":"fixture.`+event+`","attemptNumber":`+
				strconv.Itoa(attempt)+`,"n":`+n+`}`
		}
		envelope := func(items ...string) string {
			list := "["+strings.Join(items,",")+"]"
			if provider=="gocardless" { return `{"events":`+list+`}` }
			return list
		}
		readBatch := func(data []byte) []inboundResult {
			t.Helper()
			var batch struct{ Events []inboundResult `json:"events"` }
			if json.Unmarshal(data,&batch)!=nil || len(batch.Events)!=2 {
				t.Fatal("invalid batch receipts")
			}
			for _, x:=range batch.Events {
				if !uuidPattern.MatchString(x.ID) { t.Fatal("incorrect batch receipt identity") }
			}
			return batch.Events
		}
		// UseNumber must preserve 1.0e+2 rather than normalizing to 100.
		small:=record("one","fanout","1.0e+2",1)
		first:=record("one","fanout",strings.Repeat(" ",65537-len(small))+"1.0e+2",1)
		zero:=record("two","unmatched","2",1)
		body:=envelope(first,zero)
		send(source,body,false,401)
		send(foreign,body,true,404)
		initial:=readBatch(send(source,body,true,200))
		if initial[0].Routed!=2 || initial[1].Routed!=0 || initial[0].Duplicate || initial[1].Duplicate {
			t.Fatal("incorrect fanout/zero-route batch")
		}
		retry:=readBatch(send(source,envelope(record("one","fanout","1.0e+2",9),record("two","unmatched","2",9)),true,200))
		for index,x:=range retry {
			if !x.Duplicate || x.ID!=initial[index].ID { t.Fatal("canonical retry receipt changed") }
		}
		if provider=="gocardless" {
			// Earlier new record in this transaction must roll back with the
			// later conflicting existing provider ID, including meter/outbox.
			send(source,envelope(record("rollback-first","fanout","3",1),record("one","fanout","4",1)),true,409)
		}
		return
	}
	if strings.HasPrefix(mode, "provider-") {
		providerBody := func(id, event, n string) string {
			// Include distinct signed provider paths, but keep a competing
			// generic type to prove exact catalog precedence where applicable.
			fields := `"type":"`+event+`"`
			switch provider {
			case "paystack": fields = `"event":"`+event+`","type":"wrong.type"`
			case "monnify": fields = `"eventType":"`+event+`","type":"wrong.type"`
			case "lemon_squeezy": fields = `"meta":{"event_name":"`+event+`"},"type":"wrong.type"`
			}
			return `{"id":"`+id+`",`+fields+`,"n":`+n+`}`
		}
		small := providerBody("fanout-one", "fixture.fanout", "1")
		body := providerBody("fanout-one", "fixture.fanout", strings.Repeat(" ",65537-len(small))+"1")
		send(source, body, false, 401)
		send(foreign, body, true, 404)
		first := parse(send(source, body, true, 200), 2, false)
		if parse(send(source, body, true, 200), 2, true).ID != first.ID {
			t.Fatal("provider duplicate receipt changed")
		}
		if provider == "shopify" || provider == "gitbucket" || provider == "github" {
			if first.Type != provider+".event" {
				t.Fatal("unsigned provider header influenced event type")
			}
			next := parse(send(source, providerBody("fanout-one","fixture.fanout","2"), true, 200),2,false)
			if next.ID == first.ID { t.Fatal("distinct signed body reused unsigned identity") }
		} else {
			if first.Type != "fixture.fanout" { t.Fatal("incorrect signed provider event type") }
			if provider != "paystack" {
				send(source, providerBody("fanout-one","fixture.fanout","2"), true, 409)
			}
			next := parse(send(source, providerBody("zero-route","fixture.unmatched","2"), true, 200),0,false)
			if next.ID == first.ID { t.Fatal("distinct zero-route provider notification lost identity") }
		}
		return
	}
	if mode == "reference" || mode == "reference-drift" || mode == "reference-retired" {
		prefix := `{"id":"reference-one","type":"fixture.reference","data":{"reference":"buyer-a"},"n":`
		body := prefix + strings.Repeat(" ",65537-len(prefix)-2)+"1}"
		if mode=="reference-drift" {
			send(source,`{"id":"drift-ref","type":"fixture.reference","data":{"reference":"buyer-a"}}`,true,503)
			return
		}
		if mode=="reference-retired" {
			old:=parse(send(source,body,true,200),1,true)
			if old.ID!=os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_ORIGINAL_RECEIPT") {
				t.Fatal("retirement changed authenticated historical receipt")
			}
			parse(send(source,`{"id":"retired-ref","type":"fixture.reference","data":{"reference":"buyer-a"}}`,true,200),0,false)
			return
		}
		send(source,body,false,401)
		send(foreign,body,true,404)
		loaded,found,err:=managed.get(ctx,source)
		if err!=nil || !found || !loaded.ReferenceRouting { t.Fatal("trusted reference snapshot absent") }
		digest:=sha256.Sum256(loaded.snapshot)
		_,err=db.Exec(ctx,`SELECT * FROM hookstride_data.event_plan_accept_inbound($1,$2,$3,$4,$5,$6,$7,$8::text[])`,
			loaded.ID,loaded.Project,loaded.activation,digest[:],
			`{"id":"wrong-route","type":"fixture.reference","data":{"reference":"buyer-a"}}`,
			"wrong-route","fixture.reference",[]string{foreignDestination})
		var mismatch *pgconn.PgError
		if !errors.As(err,&mismatch) || mismatch.Code!="HSB02" { t.Fatal("caller-selected reference route was accepted") }
		first:=parse(send(source,body,true,200),1,false)
		if parse(send(source,body,true,200),1,true).ID!=first.ID { t.Fatal("reference duplicate changed") }
		send(source,`{"id":"reference-one","type":"fixture.reference","data":{"reference":"buyer-b"}}`,true,409)
		parse(send(source,`{"id":"unmatched-ref","type":"fixture.reference","data":{"reference":"buyer-b"},"reference":"buyer-a"}`,true,200),0,false)
		return
	}
	if mode == "advanced" {
		prefix := `{"id":"typed-one","type":"fixture.fanout","nullable":null,"n":`
		body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
		send(source, body, false, 401)
		send(foreign, body, true, 404)
		first := parse(send(source,body,true,200),1,false)
		if parse(send(source,body,true,200),1,true).ID != first.ID {
			t.Fatal("typed route duplicate changed")
		}
		send(source,`{"id":"typed-one","type":"fixture.fanout","nullable":null,"n":2}`,true,409)
		second := parse(send(source,`{"id":"typed-two","type":"fixture.fanout","nullable":null,"n":2}`,true,200),1,false)
		zero := parse(send(source,`{"id":"typed-zero","type":"fixture.fanout","n":1}`,true,200),0,false)
		if second.ID==first.ID || zero.ID==first.ID || zero.ID==second.ID {
			t.Fatal("typed route distinct receipts merged")
		}
		return
	}
	if mode == "hold-inbound" || mode == "hold-released" {
		prefix := `{"id":"fanout-one","type":"fixture.fanout","n":`
		body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
		zeroBody := `{"id":"zero-route","type":"fixture.unmatched"}`
		if mode == "hold-released" {
			first := parse(send(source, body, true, 200), 2, true)
			zero := parse(send(source, zeroBody, true, 200), 0, true)
			if first.ID != os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_ORIGINAL_RECEIPT") ||
				zero.ID != os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_ZERO_RECEIPT") ||
				first.Status != "released" || zero.Status != "released" {
				t.Fatal("held inbound receipt changed after funding")
			}
			return
		}
		first := parse(send(source, body, true, 202), 2, false)
		repeated := parse(send(source, body, true, 200), 2, true)
		if first.Status != heldCreditStatus || first.CreditHoldExpiresAt == nil ||
			repeated.ID != first.ID || repeated.Status != heldCreditStatus ||
			repeated.CreditHoldExpiresAt == nil || !repeated.CreditHoldExpiresAt.Equal(*first.CreditHoldExpiresAt) {
			t.Fatal("held inbound receipt differs")
		}
		send(source, `{"id":"fanout-one","type":"fixture.fanout","n":2}`, true, 409)
		zero := parse(send(source, zeroBody, true, 202), 0, false)
		if zero.ID == first.ID || zero.Status != heldCreditStatus || zero.CreditHoldExpiresAt == nil {
			t.Fatal("zero-route notification was not held behind older eligible work")
		}
		if parse(send(source, zeroBody, true, 200), 0, true).ID != zero.ID {
			t.Fatal("held zero-route receipt changed")
		}
		send(source, `{"id":"buffer-full","type":"fixture.fanout"}`, true, 429)
		return
	}
	if mode == "hold-expired" {
		receipt := parse(send(source, `{"id":"expired-hold","type":"fixture.fanout"}`, true, 200), 2, true)
		if receipt.ID != os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_EXPIRED_RECEIPT") ||
			receipt.Status != "expired_for_credits" {
			t.Fatal("expired inbound receipt differs")
		}
		return
	}
	if mode == "sealed-duplicate" || mode == "custom-sealed-duplicate" {
		expectedID := os.Getenv("HOOKSTRIDE_VERSIONED_INBOUND_ORIGINAL_RECEIPT")
		if !uuidPattern.MatchString(expectedID) {
			t.Fatal("historical inbound receipt identity required")
		}
		prefix := `{"id":"fanout-one","type":"fixture.fanout","n":`
		body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
		send(source, body, false, 401)
		if parse(send(source, body, true, 200), 2, true).ID != expectedID {
			t.Fatal("sealed funding changed historical receipt")
		}
		send(source, `{"id":"fanout-one","type":"fixture.fanout","n":2}`, true, 409)
		send(source, `{"id":"new-after-seal","type":"fixture.fanout"}`, true, 503)
		return
	}
	if mode == "expiry" {
		if _, found, err := managed.get(ctx, source); err != nil || !found {
			t.Fatal("source authority expired before fixture request")
		}
		started := time.Now()
		send(source, `{"id":"authority-expiry","type":"fixture.expiry"}`, true, 503)
		if time.Since(started) < 3*time.Second {
			t.Fatal("fixture failed before actual delivery insert delay")
		}
		return
	}
	if mode == "drift" {
		send(source, `{"id":"role-drift","type":"fixture.fanout"}`, true, 503)
		return
	}
	for _, query := range []string{
		"SELECT count(*) FROM hookstride_data.inbound_source_configs",
		"SELECT count(*) FROM hookstride_data.event_plan_inbound_source_projection",
		"SELECT count(*) FROM hookstride_data.inbound_receipts",
		"SELECT count(*) FROM hookstride_data.versioned_inbound_acceptance_witness",
		"SELECT hookstride_data.event_plan_debit_inbound(NULL,NULL,NULL,NULL)",
	} {
		_, err = db.Exec(ctx, query)
		var pgErr *pgconn.PgError
		if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
			t.Fatal("restricted inbound login acquired direct source/ledger access")
		}
	}
	loaded, found, err := managed.get(ctx, source)
	if err != nil || !found {
		t.Fatal("actual scoped encrypted source snapshot unavailable")
	}
	digest := sha256.Sum256(loaded.snapshot)
	_, err = db.Exec(ctx, `
	    SELECT * FROM hookstride_data.event_plan_accept_inbound(
	        $1,$2,$3,$4,$5,$6,$7,$8::text[])`,
		loaded.ID, loaded.Project, loaded.activation, digest[:],
		`{"id":"direct-mismatch","type":"fixture.fanout"}`, "direct-mismatch", "fixture.fanout",
		[]string{foreignDestination})
	var mismatch *pgconn.PgError
	if !errors.As(err, &mismatch) || mismatch.Code != "HSB02" {
		t.Fatal("foreign direct route was not refused")
	}
	// Actual raw notification is >64KiB but contains only one event.
	prefix := `{"id":"fanout-one","type":"fixture.fanout","n":`
	body := prefix + strings.Repeat(" ", 65537-len(prefix)-2) + "1}"
	send(source, body, false, 401)
	send(foreign, body, true, 404)
	receipt := parse(send(source, body, true, 200), 2, false)
	if parse(send(source, body, true, 200), 2, true).ID != receipt.ID {
		t.Fatal("duplicate notification changed receipt")
	}
	send(source, `{"id":"fanout-one","type":"fixture.fanout","n":2}`, true, 409)
	if mode == "legacy" {
		return
	}
	zero := parse(send(source, `{"id":"zero-route","type":"fixture.unmatched"}`, true, 200), 0, false)
	if zero.ID == receipt.ID {
		t.Fatal("distinct unrouted notification lost identity")
	}
	if mode == "custom" {
		return
	}
	send(source, `{"id":"exhausted","type":"fixture.fanout"}`, true, 429)
	if parse(send(source, body, true, 200), 2, true).ID != receipt.ID {
		t.Fatal("exhaustion invalidated existing inbound receipt")
	}
}

