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
	"os/exec"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestBraintreeCaptureRehearsalWithPinnedSDK(t *testing.T) {
	script := os.Getenv("HOOKSTRIDE_BRAINTREE_OFFLINE_FIXTURE_SCRIPT")
	if script == "" {
		t.Skip("set the disposable offline official SDK fixture generator")
	}
	ctx, db := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, db, 5)
	scope := testBraintreeScope
	scope.project, scope.source = tenant.project, tenant.endpoints[1]
	if err := db.QueryRow(ctx, "SELECT gen_random_uuid()::text, gen_random_uuid()::text").Scan(&scope.workspace, &scope.activation); err != nil {
		t.Fatal(err)
	}
	src := sandboxFixtureSource(scope)
	src.Routes[0].Destination = tenant.endpoints[0]
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{42}, 32))
	managed, err := newCommissionedManagedInbound(db, key)
	if err != nil {
		t.Fatal(err)
	}
	mustExec := func(query string, args ...any) {
		t.Helper()
		if _, err := db.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	state, err := json.Marshal(braintreeSandboxSnapshot{
		inboundSource: src, Workspace: scope.workspace, Activation: scope.activation,
	})
	if err != nil {
		t.Fatal(err)
	}
	nonce := make([]byte, managed.cipher.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		t.Fatal(err)
	}
	snapshot := managed.cipher.Seal(nonce, nonce, state, []byte("hookstride:go-inbound:v1:"+src.Project+":"+src.ID))
	mustExec("UPDATE hookstride_data.projects SET config_expires_at=statement_timestamp()+interval '5 min' WHERE id=$1", scope.project)
	mustExec(`INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at)
	          VALUES($1,$2,$3,statement_timestamp()+interval '5 min')`, scope.source, scope.project, snapshot)
	mustExec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)", scope.project, scope.workspace)
	mustExec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
	          VALUES($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,5,statement_timestamp()+interval '5 min')`, scope.workspace)
	mustExec(`INSERT INTO hookstride_data.managed_inbound_authority(project_id,activation_id,expires_at)
	          VALUES($1,$2,statement_timestamp()+interval '5 min')`, scope.project, scope.activation)

	fixture := func(kind string) []byte {
		t.Helper()
		out, err := exec.CommandContext(ctx, "/usr/bin/python3", script, "generate", kind).Output()
		if err != nil || len(out) == 0 || len(out) > maxPayload {
			t.Fatalf("SDK fixture generation failed: %v", err)
		}
		return out
	}
	body := fixture("check")
	nonCheck := fixture("subscription_went_past_due")
	workerToken, relayToken := strings.Repeat("ab", 32), strings.Repeat("cd", 32)
	verifier, err := newBraintreePrivateClient("/tmp/fixture-only-sdk.sock", workerToken, scope)
	if err != nil {
		t.Fatal(err)
	}
	var verifiedBodies [][]byte
	verifier.http.Transport = braintreeRoundTrip(func(r *http.Request) (*http.Response, error) {
		if r.URL.Path != "/verify" || r.Header.Get("Authorization") != "Bearer "+workerToken ||
			r.Header.Get("X-Hookstride-Workspace") != scope.workspace ||
			r.Header.Get("X-Hookstride-Project") != scope.project ||
			r.Header.Get("X-Hookstride-Source") != scope.source ||
			r.Header.Get("X-Hookstride-Activation") != scope.activation {
			t.Fatal("private verifier request lost its exact authorization scope")
		}
		raw, err := io.ReadAll(r.Body)
		if err != nil {
			return nil, err
		}
		verifiedBodies = append(verifiedBodies, raw)
		cmd := exec.CommandContext(r.Context(), "/usr/bin/python3", script, "verify")
		cmd.Stdin = bytes.NewReader(raw)
		out, err := cmd.Output()
		if err != nil {
			return nil, err
		}
		return &http.Response{StatusCode: 200, Header: http.Header{"Content-Type": {"application/json"}},
			Body: io.NopCloser(bytes.NewReader(out))}, nil
	})
	relay := (&braintreeSandboxReceiver{
		client: verifier, relayToken: relayToken, lookup: managed.getBraintreeSandbox,
		accept: postgresStore{db},
	}).handler()
	path := "/braintree-sandbox-check/" + strings.Repeat("a1", 16)
	capture, err := newBraintreeCheckCapture(path, relayToken, "/tmp/fixture-only-relay.sock", time.Now().Add(time.Minute))
	if err != nil {
		t.Fatal(err)
	}
	capture.client.Transport = braintreeRoundTrip(func(r *http.Request) (*http.Response, error) {
		if r.URL.Host != "braintree-relay.internal" || r.URL.Path != "/braintree/sandbox/" ||
			r.Header.Get("Authorization") != "Bearer "+relayToken {
			t.Fatal("capture attempted wrong private relay or leaked inbound credentials")
		}
		rr := httptest.NewRecorder()
		relay.ServeHTTP(rr, r)
		return rr.Result(), nil
	})
	fire := func(method, path string, body []byte, status int) {
		t.Helper()
		r := httptest.NewRequest(method, path, bytes.NewReader(body))
		r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		r.Header.Set("Authorization", "Bearer ignored-external-fixture-token")
		w := httptest.NewRecorder()
		capture.ServeHTTP(w, r)
		if w.Code != status || w.Body.Len() != 0 || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("non-minimal capture response: status %d", w.Code)
		}
	}
	fire(http.MethodGet, path, body, 404)
	fire(http.MethodPost, path+"?unexpected=1", body, 404)
	fire(http.MethodPost, path, append(bytes.Repeat([]byte{'x'}, maxPayload), byte('x')), 413)
	fire(http.MethodPost, path, nonCheck, 503)
	fire(http.MethodPost, path, body, 200)
	if len(verifiedBodies) != 3 || !bytes.Equal(verifiedBodies[0], nonCheck) ||
		!bytes.Equal(verifiedBodies[1], body) || !bytes.Equal(verifiedBodies[2], body) {
		t.Fatal("the two Check submissions did not preserve identical bytes")
	}
	capture.now = func() time.Time { return capture.deadline }
	fire(http.MethodPost, path, body, 404)
	if len(verifiedBodies) != 3 {
		t.Fatal("expired capture forwarded a request")
	}

	var receipts, events, quota int
	if err := db.QueryRow(ctx, `SELECT
	  (SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2),
	  (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1 AND destination_id=$3),
	  (SELECT coalesce(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1)`,
		src.Project, src.ID, src.Routes[0].Destination,
	).Scan(&receipts, &events, &quota); err != nil || receipts != 1 || events != 1 || quota != 1 {
		t.Fatalf("expected one Check receipt, event, quota debit; got %d %d %d %v", receipts, events, quota, err)
	}
	var eventID string
	if err := db.QueryRow(ctx, `SELECT id::text FROM hookstride_data.events WHERE project_id=$1`, src.Project).Scan(&eventID); err != nil {
		t.Fatal(err)
	}
	const keyForDelivery = "fixture-only-destination-signing-key"
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, err := io.ReadAll(io.LimitReader(r.Body, 8192))
		var got struct {
			ID, Type string
			Data     map[string]any
		}
		mac := hmac.New(sha256.New, []byte(keyForDelivery))
		mac.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
		mac.Write(raw)
		allFields, parseErr := parseFormData(body)
		_, normalized, normalizeErr := parseBraintreePayload(allFields)
		var expected map[string]any
		b, _ := json.Marshal(normalized)
		_ = json.Unmarshal(b, &expected)
		if err != nil || parseErr != nil || normalizeErr != nil ||
			json.Unmarshal(raw, &got) != nil || got.ID != eventID || got.Type != "check" ||
			!reflect.DeepEqual(got.Data, expected) ||
			!hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
			t.Error("test receiver could not verify signed Check delivery")
			w.WriteHeader(400)
			return
		}
		w.WriteHeader(204)
	}))
	defer receiver.Close()
	worker := deliveryWorker{
		store: postgresStore{db}, client: receiver.Client(),
		target: deliveryTarget{
			scope: destinationScope{src.Project, src.Routes[0].Destination},
			url:   receiver.URL, secret: []byte(keyForDelivery),
		},
	}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, db, eventID, 1, 204, "delivered", "delivered")
}
