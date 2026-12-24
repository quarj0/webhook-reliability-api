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
	"os"
	"strings"
	"sync"
	"testing"
	"time"
)

type nativeSDKFixture struct {
	Provider           string            `json:"provider"`
	Generator          string            `json:"generator"`
	Secret             string            `json:"secret"`
	EventType          string            `json:"eventType"`
	Body               string            `json:"body"`
	Headers            map[string]string `json:"headers"`
	ChangedBody        string            `json:"changedBody"`
	ChangedHeaders     map[string]string `json:"changedHeaders"`
	StaleHeaders       map[string]string `json:"staleHeaders"`
	NewIdentityHeaders map[string]string `json:"newIdentityHeaders"`
}

func TestExternalSDKGeneratedCallbacks(t *testing.T) {
	path := os.Getenv("HOOKSTRIDE_NATIVE_SDK_FIXTURES")
	if path == "" {
		t.Skip("generate fresh offline SDK fixtures first")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var fixtures []nativeSDKFixture
	if err := json.Unmarshal(raw, &fixtures); err != nil || len(fixtures) != 5 {
		t.Fatal("five generated provider fixtures required")
	}
	for _, f := range fixtures {
		t.Run(f.Provider, func(t *testing.T) {
			t.Logf("Independent fixture generator: %s", f.Generator)
			ctx, pool := deliveryTestDatabase(t)
			owner := seedTenant(t, ctx, pool, 12)
			foreign := seedTenant(t, ctx, pool, 12)
			source := inboundSource{ID: owner.endpoints[1], Project: owner.project, Provider: f.Provider, Secret: f.Secret,
				Routes: []inboundRoute{
					{Pattern: f.EventType, Destination: owner.endpoints[0], TypedConditions: &typedRouteConditionSet{Mode: "all", Rules: []typedRouteRule{{Path: "data.reference", Op: "eq", Value: json.RawMessage(`"fixture-314"`)}}}},
					{Pattern: f.EventType, Destination: owner.endpoints[1], TypedConditions: &typedRouteConditionSet{Mode: "all", Rules: []typedRouteRule{{Path: "data.reference", Op: "eq", Value: json.RawMessage(`"foreign"`)}}}},
				},
				Transforms: map[string][]payloadField{owner.endpoints[0]: {{Path: []string{"data", "amount"}, To: "amount"}, {Path: []string{"data", "reference"}, To: "reference"}}},
			}
			store := postgresStore{pool}
			path := "/ingest/v2/" + source.ID + "/"
			key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{11}, 32))
			managed, err := configureRuntimeManagedInbound(pool, "", key, true, true, true, false)
			if err != nil {
				t.Fatal(err)
			}
			serialized, err := json.Marshal(source)
			if err != nil {
				t.Fatal(err)
			}
			nonce := make([]byte, managed.cipher.NonceSize())
			if _, err := rand.Read(nonce); err != nil {
				t.Fatal(err)
			}
			sealed := managed.cipher.Seal(nonce, nonce, serialized, []byte("hookstride:go-inbound:v1:"+source.Project+":"+source.ID))
			exec := func(q string, args ...any) {
				t.Helper()
				if _, err := pool.Exec(ctx, q, args...); err != nil {
					t.Fatal(err)
				}
			}
			exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 min' WHERE id=$1", source.Project)
			exec("INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '5 min')", source.ID, source.Project, sealed)
			handler := api{managedSources: managed, publicManagedIngress: true, publicV2API: true, inbound: newGroupedIntake(store), reads: store}.routes()
			s := httptest.NewTLSServer(handler)
			defer s.Close()
			client := s.Client()
			send := func(path, body string, headers map[string]string, duplicate bool, want int) inboundResult {
				t.Helper()
				req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.URL+path, strings.NewReader(body))
				if err != nil {
					t.Fatal(err)
				}
				req.Header.Set("Content-Type", "application/json")
				for k, v := range headers {
					req.Header.Set(k, v)
					if duplicate && (strings.Contains(strings.ToLower(k), "signature")) {
						req.Header.Add(k, v)
					}
				}
				r, err := client.Do(req)
				if err != nil {
					t.Fatal(err)
				}
				defer r.Body.Close()
				data, err := io.ReadAll(r.Body)
				if err != nil {
					t.Fatal(err)
				}
				if r.StatusCode != want {
					t.Fatalf("expected %d, got %d: %s", want, r.StatusCode, data)
				}
				var result inboundResult
				if want == 200 && json.Unmarshal(data, &result) != nil {
					t.Fatal("missing receipt")
				}
				return result
			}
			send(path, f.Body, f.Headers, false, 404)
			exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '5 min')", source.Project)
			send(path, f.ChangedBody, f.Headers, false, 401)
			send(path, f.Body, f.Headers, true, 401)
			if f.StaleHeaders != nil {
				send(path, f.Body, f.StaleHeaders, false, 401)
			}
			send(path, f.Body, nil, false, 401)

			first := send(path, f.Body, f.Headers, false, 200)
			if first.Duplicate || first.Routed != 1 || first.ID == "" || first.Type != f.EventType {
				t.Fatalf("bad receipt %+v", first)
			}
			duplicate := send("/ingest/v1/"+source.ID+"/", f.Body, f.Headers, false, 200)
			if !duplicate.Duplicate || duplicate.ID != first.ID {
				t.Fatalf("bad duplicate %+v", duplicate)
			}
			ids := map[string]float64{first.ID: 42}
			if f.Provider == "github" || f.Provider == "paystack" {
				changed := send(path, f.ChangedBody, f.ChangedHeaders, false, 200)
				if changed.Duplicate || changed.ID == first.ID {
					t.Fatal("unsigned identity affected distinct signed body")
				}
				ids[changed.ID] = 43
			} else {
				send(path, f.ChangedBody, f.ChangedHeaders, false, 409)
			}
			if f.NewIdentityHeaders != nil {
				next := send(path, f.Body, f.NewIdentityHeaders, false, 200)
				if next.Duplicate || next.ID == first.ID {
					t.Fatal("signed new message ID collapsed")
				}
				ids[next.ID] = 42
			}
			wantCount := len(ids)
			var count int
			for _, q := range []string{
				"SELECT count(*) FROM hookstride_data.events WHERE project_id=$1",
				"SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1",
				"SELECT coalesce(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1",
				"SELECT count(*) FROM hookstride_data.delivery_outbox o JOIN hookstride_data.events e ON e.id=o.event_id WHERE e.project_id=$1",
			} {
				if err := pool.QueryRow(ctx, q, owner.project).Scan(&count); err != nil || count != wantCount {
					t.Fatalf("reconciliation %d want %d: %v: %s", count, wantCount, err, q)
				}
			}
			if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2", owner.project, owner.endpoints[1]).Scan(&count); err != nil || count != 0 {
				t.Fatal("unmatched route materialized")
			}
			events := map[string]float64{}
			receipts := map[string]string{}
			for rid, amount := range ids {
				var eventID string
				if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND idempotency_key=$2", owner.project, "inbound:"+rid).Scan(&eventID); err != nil {
					t.Fatal(err)
				}
				events[eventID] = amount
				receipts[eventID] = rid
			}
			const receiverKey = "fixture-destination-authentication-key-314"
			deliveries := map[string]int{}
			var deliveryMu sync.Mutex
			receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				raw, err := io.ReadAll(r.Body)
				var delivered struct {
					ID, Type string
					Data     map[string]any
				}
				h := hmac.New(sha256.New, []byte(receiverKey))
				h.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
				h.Write(raw)
				if err != nil || json.Unmarshal(raw, &delivered) != nil || delivered.Type != f.EventType || len(delivered.Data) != 2 || delivered.Data["amount"] != events[delivered.ID] || delivered.Data["reference"] != "fixture-314" || r.Header.Get("X-Webhook-Destination") != owner.endpoints[0] || !hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(h.Sum(nil)))) {
					t.Error("invalid signed/filtered delivery")
					w.WriteHeader(400)
					return
				}
				deliveryMu.Lock()
				deliveries[delivered.ID]++
				deliveryMu.Unlock()
				w.WriteHeader(204)
			}))
			defer receiver.Close()
			worker := deliveryWorker{store: store, client: receiver.Client(), target: deliveryTarget{scope: destinationScope{owner.project, owner.endpoints[0]}, url: receiver.URL, secret: []byte(receiverKey)}}
			for i := 0; i < wantCount; i++ {
				runClaim(t, ctx, worker, true)
			}
			runClaim(t, ctx, worker, false)
			for id := range events {
				checkAttempt(t, ctx, pool, id, 1, 204, "delivered", "delivered")
				deliveryMu.Lock()
				gotDeliveries := deliveries[id]
				deliveryMu.Unlock()
				if gotDeliveries != 1 {
					t.Fatal("duplicate/missing delivery")
				}
				read := func(key, wantProject string, want int) map[string]any {
					req, _ := http.NewRequestWithContext(ctx, http.MethodGet, s.URL+"/api/v2/events/"+id+"/", nil)
					req.Header.Set("Authorization", "Bearer "+key)
					req.Header.Set("X-Hookstride-Project", wantProject)
					r, err := client.Do(req)
					if err != nil {
						t.Fatal(err)
					}
					defer r.Body.Close()
					data, _ := io.ReadAll(r.Body)
					if r.StatusCode != want {
						t.Fatalf("history status %d want %d: %s", r.StatusCode, want, data)
					}
					value := map[string]any{}
					if want == 200 {
						if json.Unmarshal(data, &value) != nil {
							t.Fatal("bad JSON")
						}
						if strings.Contains(string(data), f.Secret) {
							t.Fatal("secret leaked")
						}
					}
					return value
				}
				detail := read(owner.key, owner.project, 200)
				read(foreign.key, owner.project, 404)
				evidence, ok := detail["inbound_receipt"].(map[string]any)
				if !ok || evidence["source_id"] != source.ID || evidence["id"] != receipts[id] || evidence["verified_provider"] != f.Provider || evidence["route_count"] != float64(1) {
					t.Fatalf("receipt mismatch %+v", evidence)
				}
				scheme := map[string]string{"standard_webhooks": "standard_webhooks", "stripe": "kv_timestamp_hmac", "github": "hmac_sha256", "paystack": "hmac_sha512"}[f.Provider]
				if f.Provider == "paystack" && strings.HasPrefix(f.Secret, "whsec_") {
					scheme = "paystack_v2"
				}
				if evidence["verification_scheme"] != scheme {
					t.Fatalf("expected scheme %q, got %+v", scheme, evidence)
				}
				stamp, ok := evidence["received_at"].(string)
				if !ok {
					t.Fatal("missing evidence time")
				}
				if _, err := time.Parse(time.RFC3339Nano, stamp); err != nil {
					t.Fatal("invalid time")
				}
				if detail["last_http_status"] != float64(204) || detail["attempt_count"] != float64(1) || detail["status"] != "delivered" {
					t.Fatal("inaccurate delivery status")
				}
				payload, ok := detail["payload"].(map[string]any)
				if !ok || len(payload) != 2 || payload["reference"] != "fixture-314" || payload["amount"] != events[id] {
					t.Fatal("incorrect retained transformed payload")
				}
			}
			exec("UPDATE hookstride_data.managed_inbound_authority SET expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1", source.Project)
			send(path, f.Body, f.Headers, false, 404)
		})
	}
}
