package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strconv"
	"strings"
	"testing"
	"time"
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
	if err := addManagedNativePreview(managed, "gitbucket", "staging-serve-public-ingress"); err != nil {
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
		conditionPath, matchingValue, wrongValue           string
	}{
		{"checkout", "Cko-Signature", "", "payment_approved", `{"id":"evt_checkout","type":"payment_approved"}`, "id", `"evt_checkout"`, `"different"`},
		{"sumsub", "X-Payload-Digest", "HMAC_SHA256_HEX", "applicantReviewed", `{"type":"applicantReviewed","reviewStatus":"completed"}`, "reviewStatus", `"completed"`, `"pending"`},
		{"standard_webhooks", "Webhook-Signature", "", "standard.event", `{"type":"standard.event","id":42}`, "id", "42", `"42"`},
		{"stripe", "Stripe-Signature", "", "invoice.paid", `{"id":"evt_native","type":"invoice.paid"}`, "id", `"evt_native"`, `"different"`},
		{"github", "X-Hub-Signature-256", "", "github.event", `{"ref":"refs/heads/main"}`, "ref", `"refs/heads/main"`, `"different"`},
		{"paystack", "X-Paystack-Signature", "", "charge.success", `{"event":"charge.success","data":{"reference":"native-fixture"}}`, "data.reference", `"native-fixture"`, `"other"`},
		{"gitbucket", "X-Hub-Signature-256", "", "gitbucket.event", `{"ref":"refs/heads/main","repository":{"name":"fixture"}}`, "ref", `"refs/heads/main"`, `"refs/heads/other"`},
		{"gitbucket", "X-Hub-Signature-256", "", "gitbucket.event", `{"ref":"refs/heads/main","repository":{"name":"other-tenant"}}`, "ref", `"refs/heads/main"`, `"refs/heads/other"`},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			tenant := seedTenant(t, ctx, pool, 8)
			source := inboundSource{
				ID: tenant.endpoints[1], Project: tenant.project, Provider: tc.provider,
				Secret: "fixture-only-" + tc.provider, Routes: []inboundRoute{
					{Pattern: tc.eventType, Destination: tenant.endpoints[0], TypedConditions: &typedRouteConditionSet{
						Mode: "all", Rules: []typedRouteRule{{Path: tc.conditionPath, Op: "eq", Value: json.RawMessage(tc.matchingValue)}},
					}},
					{Pattern: tc.eventType, Destination: tenant.endpoints[1], TypedConditions: &typedRouteConditionSet{
						Mode: "all", Rules: []typedRouteRule{{Path: tc.conditionPath, Op: "eq", Value: json.RawMessage(tc.wrongValue)}},
					}},
				},
			}
			if tc.provider == "standard_webhooks" {
				source.Secret = "whsec_" + base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{15}, 32))
			} else if tc.provider == "stripe" {
				source.Secret = "whsec_fixture_only_stripe_secret"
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
				if tc.provider == "standard_webhooks" {
					raw, _ := base64.StdEncoding.DecodeString(strings.TrimPrefix(secret, "whsec_"))
					ts := strconv.FormatInt(time.Now().Unix(), 10)
					id := "msg_native_fixture"
					mac = hmac.New(sha256.New, raw)
					mac.Write([]byte(id + "." + ts + "."))
					mac.Write(body)
					req.Header.Set("Webhook-Id", id)
					req.Header.Set("Webhook-Timestamp", ts)
					req.Header.Set(tc.signature, "v1,"+base64.StdEncoding.EncodeToString(mac.Sum(nil)))
				} else if tc.provider == "stripe" {
					ts := strconv.FormatInt(time.Now().Unix(), 10)
					mac = hmac.New(sha256.New, []byte(secret))
					mac.Write([]byte(ts + "."))
					mac.Write(body)
					req.Header.Set(tc.signature, "t="+ts+",v1="+hex.EncodeToString(mac.Sum(nil)))
				} else if tc.provider == "paystack" {
					mac = hmac.New(sha512.New, []byte(secret))
					mac.Write(body)
					req.Header.Set(tc.signature, hex.EncodeToString(mac.Sum(nil)))
				} else {
					prefix := ""
					if tc.provider == "gitbucket" || tc.provider == "github" {
						prefix = "sha256="
					}
					req.Header.Set(tc.signature, prefix+hex.EncodeToString(mac.Sum(nil)))
				}
				if algorithm != "" {
					req.Header.Set("X-Payload-Digest-Alg", algorithm)
				}
				rr := httptest.NewRecorder()
				handler.ServeHTTP(rr, req)
				if rr.Code != want || rr.Header().Get("X-Hookstride-Native-Setup") != managed.nativeSetupHeader() {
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
			if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1", source.Project).Scan(&count); err != nil || count != 1 {
				t.Fatalf("nonmatching signed route must not fan out: %d %v", count, err)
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

func TestManagedNewProviderSetupIsDeploymentWideAndSourceBound(t *testing.T) {
	const allowed = "00000000-0000-0000-0000-000000000033"
	const other = "00000000-0000-0000-0000-000000000044"
	receiver := &managedInboundSources{commissioned: true}
	src := inboundSource{Provider: "gitbucket", Project: allowed, Routes: []inboundRoute{{Pattern: "*"}}}
	if err := addManagedNativePreview(receiver, "", "staging-serve-public-ingress"); err != nil {
		t.Fatal(err)
	}
	if receiver.acceptsProvider(src, allowed) || receiver.nativeSetupHeader() != "checkout,sumsub,standard_webhooks,stripe,github,paystack" {
		t.Fatal("managed provider preview unexpectedly enabled by default")
	}
	if addManagedNativePreview(receiver, "gitbucket", "serve-public-ingress") == nil {
		t.Fatal("a non-staging receiver accepted preview settings")
	}
	if addManagedNativePreview(&managedInboundSources{}, "gitbucket", "staging-serve-public-ingress") == nil {
		t.Fatal("an uncommissioned receiver accepted preview settings")
	}
	for _, provider := range []string{"medusa_cloud", "gitbucket,medusa_cloud"} {
		if addManagedNativePreview(receiver, provider, "staging-serve-public-ingress") == nil {
			t.Fatal("unqualified provider selection was accepted")
		}
	}
	if receiver.nativeSetupHeader() != "checkout,sumsub,standard_webhooks,stripe,github,paystack" {
		t.Fatal("invalid selectors changed the default provider advertisement")
	}
	if err := addManagedNativePreview(receiver, "gitbucket", "staging-serve-public-ingress"); err != nil {
		t.Fatal(err)
	}
	if receiver.nativeSetupHeader() != "checkout,sumsub,standard_webhooks,stripe,github,paystack,gitbucket" ||
		!receiver.acceptsProvider(src, allowed) || receiver.acceptsProvider(src, other) {
		t.Fatal("deployment readiness or exact source boundary failed")
	}
	src.Provider = "medusa_cloud"
	if receiver.acceptsProvider(src, allowed) {
		t.Fatal("GitBucket preview admitted an unqualified Medusa callback")
	}
	src.Provider = "gitbucket"
	src.Project = other
	if !receiver.acceptsProvider(src, other) {
		t.Fatal("independent commissioned sources must share deployment capability")
	}
	if receiver.acceptsProvider(src, allowed) {
		t.Fatal("foreign sealed project scope accepted")
	}
}
