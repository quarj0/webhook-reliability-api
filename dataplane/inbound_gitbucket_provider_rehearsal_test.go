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
	"reflect"
	"sync/atomic"
	"testing"
)

func TestRealGitBucketPushPrivateRehearsal(t *testing.T) {
	fixture := os.Getenv("HOOKSTRIDE_SIGNED_GITBUCKET_FIXTURE")
	if fixture == "" {
		t.Skip("run the isolated GitBucket provider fixture script")
	}
	if os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL") == "" {
		t.Fatal("a disposable Go PostgreSQL test database is required")
	}
	type capture struct {
		Headers map[string]string
		Body    []byte
		Secret  string
	}
	data, err := os.ReadFile(fixture)
	if err != nil {
		t.Fatal("required local provider capture unavailable")
	}
	var request capture
	if json.Unmarshal(data, &request) != nil || len(request.Body) == 0 || len(request.Secret) == 0 {
		t.Fatal("invalid local capture")
	}
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 8)
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{11}, 32))
	managed, err := configureRuntimeManagedInbound(pool, "", key, true, true, true, false)
	if err != nil {
		t.Fatal(err)
	}
	if err = addManagedNativePreview(managed, tenant.project, "gitbucket", "staging-serve-public-ingress"); err != nil {
		t.Fatal(err)
	}
	source := inboundSource{ID: tenant.endpoints[1], Project: tenant.project, Provider: "gitbucket", Secret: request.Secret,
		Routes: []inboundRoute{{Pattern: "gitbucket.event", Destination: tenant.endpoints[0],
			TypedConditions: &typedRouteConditionSet{Mode: "all", Rules: []typedRouteRule{
				{Path: "ref", Op: "exists"}, {Path: "repository", Op: "exists"},
			}}}}}
	raw, err := json.Marshal(source)
	if err != nil {
		t.Fatal(err)
	}
	nonce := make([]byte, managed.cipher.NonceSize())
	if _, err = rand.Read(nonce); err != nil {
		t.Fatal(err)
	}
	aad := []byte("hookstride:go-inbound:v1:" + source.Project + ":" + source.ID)
	cipher := managed.cipher.Seal(nonce, nonce, raw, aad)
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 min' WHERE id=$1", source.Project)
	exec("INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at) VALUES($1,$2,$3,clock_timestamp()+interval '5 min')", source.ID, source.Project, cipher)
	handler := (api{managedSources: managed, publicManagedIngress: true, publicV2API: true, inbound: newGroupedIntake(postgresStore{pool})}).routes()
	send := func(want int) {
		t.Helper()
		r := httptest.NewRequest(http.MethodPost, "/ingest/v2/"+source.ID+"/", bytes.NewReader(request.Body))
		for k, v := range request.Headers {
			r.Header.Set(k, v)
		}
		if r.Header.Get("X-GitHub-Event") != "push" || r.Header.Get("X-Hub-Signature-256") == "" {
			t.Fatal("missing provider wire metadata")
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("callback HTTP status %d, want %d", w.Code, want)
		}
	}
	send(http.StatusNotFound)
	exec("INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) VALUES($1,clock_timestamp()+interval '5 min')", source.Project)
	send(http.StatusOK)
	send(http.StatusOK)
	var events int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2 AND event_type='gitbucket.event'", source.Project, tenant.endpoints[0]).Scan(&events); err != nil || events != 1 {
		t.Fatalf("want one durable routed event, got %d (%v)", events, err)
	}
	var receipts int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2", source.Project, source.ID).Scan(&receipts); err != nil || receipts != 1 {
		t.Fatalf("want one durable intake receipt, got %d (%v)", receipts, err)
	}

	var units int
	if err := pool.QueryRow(ctx, "SELECT coalesce(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1", source.Project).Scan(&units); err != nil || units != 1 {
		t.Fatalf("want one quota debit, got %d (%v)", units, err)
	}
	var eventID string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$2", source.Project, tenant.endpoints[0]).Scan(&eventID); err != nil {
		t.Fatal(err)
	}
	const deliverySecret = "synthetic-local-destination-signing-key"
	var deliveries atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
		var event struct {
			ID   string
			Type string
			Data map[string]any
		}
		var original map[string]any
		h := hmac.New(sha256.New, []byte(deliverySecret))
		h.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
		h.Write(body)
		if err != nil || json.Unmarshal(body, &event) != nil || json.Unmarshal(request.Body, &original) != nil ||
			event.ID != eventID || event.Type != "gitbucket.event" || !reflect.DeepEqual(event.Data, original) ||
			r.Header.Get("X-Webhook-Destination") != tenant.endpoints[0] ||
			!hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(h.Sum(nil)))) {
			t.Error("local receiver did not verify exact signed delivery")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		deliveries.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: postgresStore{pool}, client: receiver.Client(), target: deliveryTarget{
		scope: destinationScope{source.Project, tenant.endpoints[0]}, url: receiver.URL, secret: []byte(deliverySecret),
	}}
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, false)
	checkAttempt(t, ctx, pool, eventID, 1, http.StatusNoContent, "delivered", "delivered")
	if deliveries.Load() != 1 {
		t.Fatalf("want one signed delivery, got %d", deliveries.Load())
	}
}
