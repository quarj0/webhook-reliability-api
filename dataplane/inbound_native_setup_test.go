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
	"strings"
	"testing"
)

func TestManagedNativeSetupRollout(t *testing.T) {
	for _, provider := range managedNativeSetupProviders {
		source := inboundSource{Provider: provider, Routes: []inboundRoute{{Pattern: "*"}}}
		if provider == "standard_webhooks" {
			source.Secret = "whsec_" + base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{1}, 32))
		}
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
	for _, tc := range []struct{ provider, signature, algorithm, eventType, payload string }{
		{"checkout", "Cko-Signature", "", "payment_approved", `{"id":"evt_checkout","type":"payment_approved"}`},
		{"sumsub", "X-Payload-Digest", "HMAC_SHA256_HEX", "applicantReviewed", `{"type":"applicantReviewed","reviewStatus":"completed"}`},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			tenant := seedTenant(t, ctx, pool, 8)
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
			send := func(secret, algorithm string, want int) {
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
				if rr.Code != want || rr.Header().Get("X-Hookstride-Native-Setup") != "checkout,sumsub,standard_webhooks" {
					t.Fatalf("status=%d want=%d: %s", rr.Code, want, rr.Body.String())
				}
			}
			send(source.Secret, tc.algorithm, http.StatusNotFound)
			exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '5 min')", source.Project)
			send("different-fixture-secret", tc.algorithm, http.StatusUnauthorized)
			if tc.algorithm != "" {
				send(source.Secret, "", http.StatusUnauthorized)
			}
			send(source.Secret, tc.algorithm, http.StatusOK)
			send(source.Secret, tc.algorithm, http.StatusOK)
			var count int
			if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2", source.Project, source.Routes[0].Destination).Scan(&count); err != nil || count != 1 {
				t.Fatalf("want exactly one queued delivery: %d %v", count, err)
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

func TestManagedStandardWebhookCredentialAndHeaderIdentity(t *testing.T) {
	valid := "whsec_" + base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{1}, 32))
	if !validManagedStandardSecret(valid) {
		t.Fatal("valid canonical credential refused")
	}
	for _, secret := range []string{strings.TrimPrefix(valid, "whsec_"), valid + "\n", "whsec_invalid", "whsec_" + base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{1}, 8))} {
		if validManagedStandardSecret(secret) {
			t.Fatal("invalid managed standard credential accepted")
		}
	}
	headers := http.Header{"Webhook-Id": []string{"fixture-notification"}, "Webhook-Timestamp": []string{"123"}, "Webhook-Signature": []string{"v1,fixture"}}
	if id, ok := standardWebhookIdentity(headers); !ok || id != "fixture-notification" {
		t.Fatal("exact notification identity refused")
	}
	for _, name := range []string{"Webhook-Id", "Webhook-Timestamp", "Webhook-Signature"} {
		duplicate := headers.Clone()
		duplicate.Add(name, duplicate.Get(name))
		if _, ok := standardWebhookIdentity(duplicate); ok {
			t.Fatal("ambiguous duplicate accepted", name)
		}
	}
	headers.Set("Webhook-Id", "invalid whitespace")
	if _, ok := standardWebhookIdentity(headers); ok {
		t.Fatal("ambiguous identifier accepted")
	}
}
