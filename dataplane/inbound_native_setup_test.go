package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"testing"
)

func TestManagedNativeSetupRollout(t *testing.T) {
	for _, provider := range managedNativeSetupProviders {
		source := inboundSource{Provider: provider, Routes: []inboundRoute{{Pattern: "*"}}}
		if validManagedProvider(source, false) || !validManagedProvider(source, true) {
			t.Fatalf("%s must be fleet-only", provider)
		}
		source.Routes = nil
		if validManagedProvider(source, true) {
			t.Fatalf("%s accepted without an active route", provider)
		}
	}
	if validManagedProvider(inboundSource{
		Provider: "cloudinary", Routes: []inboundRoute{{Pattern: "*"}},
	}, true) {
		t.Fatal("read-only catalog entries must not be provisioned")
	}
}

func TestManagedNativeSourcesAcceptSignedEvents(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{11}, 32))
	managed, err := configureRuntimeManagedInbound(pool, "", key, true, true, true, false)
	if err != nil {
		t.Fatal(err)
	}
	handler := (api{
		managedSources: managed, publicManagedIngress: true, publicV2API: true,
		inbound: newGroupedIntake(postgresStore{pool}),
	}).routes()
	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, tc := range []struct {
		provider, signature, algorithm, eventType, payload string
		preview                                            bool
	}{
		{"checkout", "Cko-Signature", "", "payment_approved", `{"id":"evt_checkout","type":"payment_approved"}`, false},
		{"sumsub", "X-Payload-Digest", "HMAC_SHA256_HEX", "applicantReviewed", `{"type":"applicantReviewed","reviewStatus":"completed"}`, false},
		{"razorpay", "X-Razorpay-Signature", "", "payment.captured",
			`{"entity":"event","event":"payment.captured","payload":{"payment":{"entity":{"id":"pay_fixture"}}}}`, true},
		{"lemon_squeezy", "X-Signature", "", "order_created",
			`{"meta":{"event_name":"order_created","test_mode":true},"data":{"type":"orders","id":"41"}}`, true},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			tenant := seedTenant(t, ctx, pool, 8)
			wantHeader := "checkout,sumsub"
			if tc.preview {
				if err := addManagedNativePreview(managed, tenant.project, "staging-serve-public-ingress"); err != nil {
					t.Fatal(err)
				}
				defer func() { managed.previewProject = "" }()
				wantHeader += ",gitbucket,medusa_cloud,razorpay,lemon_squeezy"
			}
			source := inboundSource{
				ID: tenant.endpoints[1], Project: tenant.project, Provider: tc.provider,
				Secret: "fixture-only-" + tc.provider, Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}},
			}
			data, err := json.Marshal(source)
			if err != nil {
				t.Fatal(err)
			}
			nonce := make([]byte, managed.cipher.NonceSize())
			if _, err := rand.Read(nonce); err != nil {
				t.Fatal(err)
			}
			snapshot := managed.cipher.Seal(nonce, nonce, data, []byte("hookstride:go-inbound:v1:"+source.Project+":"+source.ID))
			exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 min' WHERE id=$1", source.Project)
			exec("INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '5 min')", source.ID, source.Project, snapshot)
			send := func(secret, algorithm string, want int) inboundResult {
				t.Helper()
				body := []byte(tc.payload)
				mac := hmac.New(sha256.New, []byte(secret))
				mac.Write(body)
				req := httptest.NewRequest(http.MethodPost, "/ingest/v2/"+source.ID+"/", bytes.NewReader(body))
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set(tc.signature, hex.EncodeToString(mac.Sum(nil)))
				if algorithm != "" {
					req.Header.Set("X-Payload-Digest-Alg", algorithm)
				}
				rr := httptest.NewRecorder()
				handler.ServeHTTP(rr, req)
				if rr.Code != want || rr.Header().Get("X-Hookstride-Native-Setup") != wantHeader {
					t.Fatalf("status=%d want=%d: %s", rr.Code, want, rr.Body.String())
				}
				var result inboundResult
				if want == http.StatusOK && json.Unmarshal(rr.Body.Bytes(), &result) != nil {
					t.Fatal("Go did not return a durable inbound receipt")
				}
				return result
			}
			send(source.Secret, tc.algorithm, http.StatusNotFound)
			exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '5 min')", source.Project)
			send("different-fixture-secret", tc.algorithm, http.StatusUnauthorized)
			if tc.algorithm != "" {
				send(source.Secret, "", http.StatusUnauthorized)
			}
			first := send(source.Secret, tc.algorithm, http.StatusOK)
			retry := send(source.Secret, tc.algorithm, http.StatusOK)
			if first.ID == "" || first.Duplicate || !retry.Duplicate ||
				first.ID != retry.ID || first.Type != tc.eventType || first.Routed != 1 {
				t.Fatalf("retry did not reuse the classified committed receipt: %+v %+v", first, retry)
			}
			var receipts, deliveries, charged int
			err = pool.QueryRow(ctx, `SELECT
				(SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2),
				(SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$3),
				(SELECT COALESCE(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1)`,
				source.Project, source.ID, source.Routes[0].Destination,
			).Scan(&receipts, &deliveries, &charged)
			if err != nil || receipts != 1 || deliveries != 1 || charged != 1 {
				t.Fatalf("want one committed receipt, delivery and quota debit: %d %d %d %v", receipts, deliveries, charged, err)
			}
			var eventID string
			if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2", source.Project, source.Routes[0].Destination).Scan(&eventID); err != nil {
				t.Fatal(err)
			}
			const deliverySecret = "native-setup-fixture-destination-secret"
			receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				body, err := io.ReadAll(io.LimitReader(r.Body, 8192))
				var event struct {
					ID   string
					Type string
					Data map[string]any
				}
				var original map[string]any
				mac := hmac.New(sha256.New, []byte(deliverySecret))
				mac.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
				mac.Write(body)
				if err != nil || json.Unmarshal(body, &event) != nil ||
					json.Unmarshal([]byte(tc.payload), &original) != nil ||
					event.ID != eventID || event.Type != tc.eventType ||
					!reflect.DeepEqual(event.Data, original) ||
					r.Header.Get("X-Webhook-Destination") != source.Routes[0].Destination ||
					!hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")),
						[]byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
					t.Error("receiver could not verify the expected signed Hookstride event")
					w.WriteHeader(http.StatusBadRequest)
					return
				}
				w.WriteHeader(http.StatusNoContent)
			}))
			defer receiver.Close()
			worker := deliveryWorker{
				store: postgresStore{pool}, client: receiver.Client(),
				target: deliveryTarget{
					scope: destinationScope{source.Project, source.Routes[0].Destination},
					url:   receiver.URL, secret: []byte(deliverySecret),
				},
			}
			runClaim(t, ctx, worker, true)
			checkAttempt(t, ctx, pool, eventID, 1, http.StatusNoContent, "delivered", "delivered")
		})
	}
}

func TestManagedNewProviderSetupIsStagingAndProjectBound(t *testing.T) {
	const allowed = "00000000-0000-0000-0000-000000000033"
	const other = "00000000-0000-0000-0000-000000000044"
	receiver := &managedInboundSources{commissioned: true}
	src := inboundSource{Provider: "gitbucket", Project: allowed, Routes: []inboundRoute{{Pattern: "*"}}}
	if receiver.acceptsProvider(src, allowed) || receiver.nativeSetupHeader() != "checkout,sumsub" {
		t.Fatal("managed provider preview unexpectedly enabled by default")
	}
	if addManagedNativePreview(receiver, allowed, "serve-public-ingress") == nil {
		t.Fatal("a non-staging receiver accepted preview settings")
	}
	if addManagedNativePreview(&managedInboundSources{}, allowed, "staging-serve-public-ingress") == nil {
		t.Fatal("an uncommissioned receiver accepted preview settings")
	}
	if err := addManagedNativePreview(receiver, allowed, "staging-serve-public-ingress"); err != nil {
		t.Fatal(err)
	}
	if !receiver.acceptsProvider(src, allowed) || receiver.acceptsProvider(src, other) {
		t.Fatal("preview setup crossed project boundaries")
	}
	for _, provider := range []string{"medusa_cloud", "razorpay", "lemon_squeezy"} {
		src.Provider = provider
		if !receiver.acceptsProvider(src, allowed) || receiver.acceptsProvider(src, other) {
			t.Fatalf("approved provider %s is unavailable or crossed project boundaries", provider)
		}
	}
	for _, provider := range []string{"mux", "paddle", "braintree", "sendgrid"} {
		src.Provider = provider
		if receiver.acceptsProvider(src, allowed) {
			t.Fatalf("unapproved provider %s entered the pilot", provider)
		}
	}
	src.Provider = "lemon_squeezy"
	src.Project = other
	if receiver.acceptsProvider(src, allowed) {
		t.Fatal("foreign sealed project scope accepted")
	}
}
