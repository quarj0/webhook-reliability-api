package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

var testBraintreeScope = braintreeSandboxScope{
	"00000000-0000-0000-0000-000000000011",
	"00000000-0000-0000-0000-000000000012",
	"00000000-0000-0000-0000-000000000013",
	"00000000-0000-0000-0000-000000000014",
}

type braintreeAcceptFixture func(context.Context, inboundSource, inboundMessage) (inboundResult, error)

func (f braintreeAcceptFixture) acceptInbound(ctx context.Context, s inboundSource, m inboundMessage) (inboundResult, error) {
	return f(ctx, s, m)
}

func sandboxFixtureSource(scope braintreeSandboxScope) inboundSource {
	return inboundSource{
		ID: scope.source, Project: scope.project, Provider: "braintree",
		Routes:   []inboundRoute{{Pattern: "check", Destination: "00000000-0000-0000-0000-000000000015"}},
		snapshot: []byte("fixture"), activation: scope.activation, workspace: scope.workspace,
	}
}

func sandboxFixtureForm() (string, string, string) {
	xml := []byte("<notification><kind>check</kind><timestamp>2026-12-20T07:00:00Z</timestamp></notification>")
	b64 := base64.StdEncoding.EncodeToString(xml)
	payload := url.QueryEscape(b64[:30] + "\n" + b64[30:])
	checksum := sha256.Sum256(xml)
	return "bt_payload=" + payload + "&bt_signature=fixture%7Csig", "bt_signature=fixture%7Crotated&bt_payload=" + payload, hex.EncodeToString(checksum[:])
}

func sandboxFixtureRequest(h http.Handler, token, form string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(http.MethodPost, "/braintree/sandbox/", strings.NewReader(form))
	r.Header.Set("Authorization", "Bearer "+token)
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func TestBraintreeSandboxPrivateReceiverFailClosedAndDurableAck(t *testing.T) {
	scope := testBraintreeScope
	src := sandboxFixtureSource(scope)
	token, relayToken := strings.Repeat("ab", 32), strings.Repeat("cd", 32)
	form, retry, digest := sandboxFixtureForm()
	var steps []string
	mismatch := false
	verifierStatus := 200
	var saved inboundMessage
	acceptErr := errors.New("synthetic commit failure")
	client, err := newBraintreePrivateClient("/tmp/braintree-test-verifier.sock", token, scope)
	if err != nil {
		t.Fatal(err)
	}
	client.http.Transport = braintreeRoundTrip(func(r *http.Request) (*http.Response, error) {
		steps = append(steps, "verify")
		if r.URL.Path != "/verify" || r.Header.Get("Authorization") != "Bearer "+token {
			t.Fatal("wrong private operation")
		}
		return &http.Response{StatusCode: verifierStatus, Header: http.Header{"Content-Type": {"application/json"}},
			Body: io.NopCloser(strings.NewReader(`{"kind":"check","occurred_at":"2026-12-20T07:00:00Z","receipt_key":"` + digest + `"}`))}, nil
	})
	a := braintreeSandboxReceiver{
		client: client, relayToken: relayToken,
		lookup: func(_ context.Context, got braintreeSandboxScope) (inboundSource, bool, error) {
			steps = append(steps, "scope")
			if got != scope {
				t.Fatal("unexpected scope")
			}
			result := src
			if mismatch {
				result.workspace = result.ID
			}
			return result, true, nil
		},
		accept: braintreeAcceptFixture(func(_ context.Context, got inboundSource, msg inboundMessage) (inboundResult, error) {
			steps = append(steps, "accept")
			if got.braintreeScope() != scope || msg.Key != digest || msg.Type != "check" ||
				len(msg.Destinations) != 1 || !json.Valid(msg.Body) {
				t.Fatal("wrong atomic acceptance arguments")
			}
			if acceptErr != nil {
				return inboundResult{}, acceptErr
			}
			duplicate := saved.Key != ""
			if duplicate && (saved.Fingerprint != msg.Fingerprint || !bytes.Equal(saved.Body, msg.Body)) {
				t.Fatal("retry changed content or idempotency")
			}
			saved = msg
			return inboundResult{ID: "fixture-receipt", Type: msg.Type, Routed: 1, Duplicate: duplicate}, nil
		}),
	}
	h := a.handler()
	type scenario struct {
		name, token, body, order string
		status                   int
		duplicate                bool
	}
	try := func(tc scenario) {
		t.Helper()
		steps = nil
		w := sandboxFixtureRequest(h, tc.token, tc.body)
		if w.Code != tc.status || strings.Join(steps, ",") != tc.order {
			t.Fatalf("%s: status=%d steps=%v", tc.name, w.Code, steps)
		}
		if tc.status == 200 && (!strings.Contains(w.Body.String(), "fixture-receipt") ||
			strings.Contains(w.Body.String(), `"duplicate":true`) != tc.duplicate) {
			t.Fatal("did not return receipt after acceptance")
		}
	}
	try(scenario{"unauthorized", token, form, "", 404, false})
	mismatch = true
	try(scenario{"workspace mismatch", relayToken, form, "scope", 404, false})
	mismatch = false
	verifierStatus = 401
	try(scenario{"invalid signature", relayToken, form, "scope,verify", 401, false})
	verifierStatus = 200
	try(scenario{"commit failure", relayToken, form, "scope,verify,accept", 503, false})
	acceptErr = nil
	try(scenario{"signed Check POST", relayToken, form, "scope,verify,accept", 200, false})
	try(scenario{"retry", relayToken, retry, "scope,verify,accept", 200, true})
}

func TestBraintreeSandboxReceiverStagingOptInAndNoPublicRoute(t *testing.T) {
	dev := managedInboundSources{commissioned: true}
	accept := braintreeAcceptFixture(func(context.Context, inboundSource, inboundMessage) (inboundResult, error) {
		t.Fatal("authorization or configuration test unexpectedly accepted notification")
		return inboundResult{}, nil
	})
	scope := testBraintreeScope
	env := map[string]string{
		"HOOKSTRIDE_BRAINTREE_PRIVATE_MODE":   "sandbox-only",
		"HOOKSTRIDE_BRAINTREE_PRIVATE_TOKEN":  strings.Repeat("ab", 32),
		"HOOKSTRIDE_BRAINTREE_RELAY_TOKEN":    strings.Repeat("cd", 32),
		"HOOKSTRIDE_BRAINTREE_PRIVATE_SOCKET": "/tmp/braintree-test-verifier.sock",
		"HOOKSTRIDE_BRAINTREE_RELAY_SOCKET":   "/tmp/braintree-test-relay.sock",
		"HOOKSTRIDE_BRAINTREE_WORKSPACE_ID":   scope.workspace,
		"HOOKSTRIDE_BRAINTREE_PROJECT_ID":     scope.project,
		"HOOKSTRIDE_BRAINTREE_SOURCE_ID":      scope.source,
		"HOOKSTRIDE_BRAINTREE_ACTIVATION_ID":  scope.activation,
	}
	get := func(k string) string { return env[k] }
	if r, err := configureBraintreeSandboxReceiver(get, false, &dev, accept); err == nil || r != nil {
		t.Fatal("normal runtime allowed staging verifier")
	}
	if r, err := configureBraintreeSandboxReceiver(get, true, nil, accept); err == nil || r != nil {
		t.Fatal("uncommissioned runtime allowed staging verifier")
	}
	if r, err := configureBraintreeSandboxReceiver(get, true, &dev, accept); err != nil || r == nil {
		t.Fatalf("scoped staging runtime did not create private receiver: %v", err)
	}
	env["HOOKSTRIDE_BRAINTREE_PRIVATE_MODE"] = ""
	if r, err := configureBraintreeSandboxReceiver(get, true, &dev, accept); err != nil || r != nil {
		t.Fatal("private verifier must be off by default")
	}
	routes := (api{managedSources: &dev, publicManagedIngress: true, publicV2API: true}).routes()
	if got := sandboxFixtureRequest(routes, env["HOOKSTRIDE_BRAINTREE_RELAY_TOKEN"], "fixture").Code; got != 404 {
		t.Fatalf("private path exposed on main ingress server: %d", got)
	}
	if strings.Contains(managedNativeSetupHeader(), "braintree") {
		t.Fatal("sandbox provider must not be advertised as supported")
	}
}

// This uses the repository's exact disposable loopback PostgreSQL gate. It
// never connects to a configured dev or production database.
func TestBraintreeSandboxPostgresAuthorityAndRetryReceipt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 5)
	scope := testBraintreeScope
	scope.project = tenant.project
	scope.source = tenant.endpoints[1]
	if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text").Scan(&scope.workspace); err != nil {
		t.Fatal(err)
	}
	source := sandboxFixtureSource(scope)
	source.Routes[0].Destination = tenant.endpoints[0]
	managed, err := newCommissionedManagedInbound(pool,
		base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{22}, 32)))
	if err != nil {
		t.Fatal(err)
	}
	exec := func(stmt string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, stmt, args...); err != nil {
			t.Fatal(err)
		}
	}
	// Generate a unique activation ID in the disposable database.
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at)
	         VALUES($1,clock_timestamp()+interval '5 min') RETURNING activation_id::text`,
		scope.project).Scan(&scope.activation); err != nil {
		t.Fatal(err)
	}
	plain, err := json.Marshal(braintreeSandboxSnapshot{
		inboundSource: source, Workspace: scope.workspace, Activation: scope.activation,
	})
	if err != nil {
		t.Fatal(err)
	}
	nonce := bytes.Repeat([]byte{41}, managed.cipher.NonceSize()) // disposable fixture key
	snapshot := managed.cipher.Seal(nonce, nonce, plain,
		[]byte("hookstride:go-inbound:v1:"+scope.project+":"+scope.source))
	exec(`UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 min' WHERE id=$1`,
		scope.project)
	exec(`INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at)
	      VALUES($1,$2,$3,clock_timestamp()+interval '5 min')`, scope.source, scope.project, snapshot)
	exec(`INSERT INTO hookstride_data.workspace_intake_projects(project_id, workspace_id) VALUES($1,$2)`,
		scope.project, scope.workspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
	      VALUES($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,5,clock_timestamp()+interval '5 min')
	      ON CONFLICT(workspace_id,month) DO UPDATE SET allocated=5,consumed=0,expires_at=EXCLUDED.expires_at`,
		scope.workspace)
	other := scope
	other.workspace = scope.source
	if _, ok, err := managed.getBraintreeSandbox(ctx, other); err != nil || ok {
		t.Fatalf("other workspace resolved the persisted source: %v %v", ok, err)
	}
	other = scope
	other.activation = scope.source
	if _, ok, err := managed.getBraintreeSandbox(ctx, other); err != nil || ok {
		t.Fatalf("stale activation resolved the persisted source: %v %v", ok, err)
	}
	if _, ok, err := managed.get(ctx, scope.source); err != nil || ok {
		t.Fatalf("ordinary ingress resolved the private provider: %v %v", ok, err)
	}
	resolved, ok, err := managed.getBraintreeSandbox(ctx, scope)
	if err != nil || !ok || resolved.braintreeScope() != scope {
		t.Fatalf("commissioned source not resolved: %v %v", ok, err)
	}
	form, retry, digest := sandboxFixtureForm()
	verified := braintreeVerifiedNotification{Kind: "check", ReceiptKey: digest}
	first, err := braintreeSandboxMessage(resolved, []byte(form), verified)
	if err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	// Move the persisted workspace after lookup, before acceptance. The
	// transaction must reject it before creating a receipt or quota debit.
	exec(`UPDATE hookstride_data.workspace_intake_projects SET workspace_id=$2 WHERE project_id=$1`,
		scope.project, scope.source)
	if _, err := store.acceptInbound(ctx, resolved, first); !errors.Is(err, errDestination) {
		t.Fatalf("stale persisted workspace could write: %v", err)
	}
	exec(`UPDATE hookstride_data.workspace_intake_projects SET workspace_id=$2 WHERE project_id=$1`,
		scope.project, scope.workspace)
	accepted, err := store.acceptInbound(ctx, resolved, first)
	if err != nil || accepted.Duplicate || accepted.Routed != 1 {
		t.Fatalf("sandbox receipt did not commit: %+v %v", accepted, err)
	}
	second, err := braintreeSandboxMessage(resolved, []byte(retry), verified)
	if err != nil {
		t.Fatal(err)
	}
	duplicate, err := store.acceptInbound(ctx, resolved, second)
	if err != nil || !duplicate.Duplicate || duplicate.ID != accepted.ID {
		t.Fatalf("signed retry did not reuse committed receipt: %+v %v", duplicate, err)
	}
	var charged, receipts, events int
	err = pool.QueryRow(ctx, `SELECT
	      (SELECT sum(accepted)::integer FROM hookstride_data.monthly_usage WHERE project_id=$1),
	      (SELECT count(*)::integer FROM hookstride_data.inbound_receipts WHERE project_id=$1 AND source_id=$2),
	      (SELECT count(*)::integer FROM hookstride_data.events WHERE project_id=$1)`,
		scope.project, scope.source).Scan(&charged, &receipts, &events)
	if err != nil || charged != 1 || receipts != 1 || events != 1 {
		t.Fatalf("expected one atomic charge, receipt and event: %d %d %d %v", charged, receipts, events, err)
	}
}
