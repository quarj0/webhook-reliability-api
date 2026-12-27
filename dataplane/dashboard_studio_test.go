package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	studioFixtureWorkspace = "53fdfd91-7cdf-47bd-a3ca-63c943448ce2"
	studioFixtureGrant     = "095d2b9d-e9ad-484e-9626-f4152c24c89b"
	studioFixtureHandoff   = "8bb4f954-e580-4b10-9a6b-6ce369d2b16d"
	studioFixtureRequest   = "fe99b62b-adfd-4263-8857-f31079c458ab"
	studioFixtureSecond    = "9457f6b3-a3f8-4e5c-9c95-ebc2d26e57de"
	studioFixtureLegacy    = "a4a9af3d-1d53-4925-857f-554978da80a1"
)

func studioFixtureSigner() ed25519.PrivateKey {
	// Test-only reproducible seed; never an operational signing key.
	return ed25519.NewKeyFromSeed(bytes.Repeat([]byte{0x39}, ed25519.SeedSize))
}

func studioSignedRequest(t *testing.T, command dashboardStudioCommand, signer ed25519.PrivateKey) *http.Request {
	t.Helper()
	body, err := json.Marshal(command)
	if err != nil {
		t.Fatal(err)
	}
	request := httptest.NewRequest("POST", dashboardStudioPrefix+command.Action+"/", bytes.NewReader(body))
	request.Header.Set(dashboardStudioKeyID, "fixture")
	request.Header.Set(dashboardStudioSignature, base64.RawURLEncoding.EncodeToString(ed25519.Sign(signer, body)))
	return request
}

func studioFixtureCommand(scope dashboardStudioScope, action, id, payload string) dashboardStudioCommand {
	stamp := time.Now().Unix()
	scope.Expires = stamp + 20
	command := dashboardStudioCommand{dashboardStudioScope: scope, Contract: dashboardStudioContract, Action: action, Issued: stamp}
	if action == "dispatch" || action == "quick" {
		command.RequestID = id
		command.EventType = "studio.booking.paid"
		if action == "quick" {
			command.EventType = dashboardQuickEventType
		}
		command.PayloadJSON = payload
		digest := sha256.Sum256([]byte(payload))
		command.PayloadDigest = hex.EncodeToString(digest[:])
	}
	return command
}

func TestDashboardStudioSignaturesAndPublicRouteIsolation(t *testing.T) {
	signer := studioFixtureSigner()
	keys := map[string]ed25519.PublicKey{"fixture": signer.Public().(ed25519.PublicKey)}
	scope := dashboardStudioScope{Project: studioFixtureRequest, Workspace: studioFixtureWorkspace, Destination: studioFixtureSecond, Handoff: studioFixtureHandoff, Generation: 1}
	base := studioFixtureCommand(scope, "dispatch", studioFixtureRequest, `{"amount":9007199254740993}`)
	table := []struct {
		name   string
		adjust func(*dashboardStudioCommand)
		alter  func(*http.Request)
		want   bool
	}{
		{"exact", nil, nil, true},
		{"payload digest mismatch", func(c *dashboardStudioCommand) { c.PayloadJSON = `{"amount":1}` }, nil, false},
		{"expires", func(c *dashboardStudioCommand) { c.Issued -= 40; c.Expires -= 40 }, nil, false},
		{"future", func(c *dashboardStudioCommand) { c.Issued += 60; c.Expires += 60 }, nil, false},
		{"foreign audience", func(c *dashboardStudioCommand) { c.Contract = "hookstride.replay.v1" }, nil, false},
		{"unknown key id", nil, func(r *http.Request) { r.Header.Set(dashboardStudioKeyID, "retired") }, false},
		{"duplicated signature", nil, func(r *http.Request) { r.Header.Add(dashboardStudioSignature, r.Header.Get(dashboardStudioSignature)) }, false},
		{"edited wire bytes", nil, func(r *http.Request) { r.Body = io.NopCloser(strings.NewReader(`{}`)) }, false},
	}
	for _, tc := range table {
		t.Run(tc.name, func(t *testing.T) {
			command := base
			if tc.adjust != nil {
				tc.adjust(&command)
			}
			req := studioSignedRequest(t, command, signer)
			if tc.alter != nil {
				tc.alter(req)
			}
			_, ok := readDashboardStudioCommand(httptest.NewRecorder(), req, keys, "dispatch", time.Now())
			if ok != tc.want {
				t.Fatalf("authorization result=%v", ok)
			}
		})
	}
	t.Run("public trust overlap and retirement", func(t *testing.T) {
		next := ed25519.NewKeyFromSeed(bytes.Repeat([]byte{0x62}, ed25519.SeedSize))
		keyText := func(key ed25519.PrivateKey) string {
			return base64.RawURLEncoding.EncodeToString(key.Public().(ed25519.PublicKey))
		}
		overlap, err := studioVerificationKeys(
			`{"fixture":"` + keyText(signer) + `","next":"` + keyText(next) + `"}`,
		)
		if err != nil {
			t.Fatal(err)
		}
		retired, err := studioVerificationKeys(`{"next":"` + keyText(next) + `"}`)
		if err != nil {
			t.Fatal(err)
		}
		authorization := func(ring map[string]ed25519.PublicKey, name string, key ed25519.PrivateKey) bool {
			request := studioSignedRequest(t, base, key)
			request.Header.Set(dashboardStudioKeyID, name)
			_, ok := readDashboardStudioCommand(httptest.NewRecorder(), request, ring, "dispatch", time.Now())
			return ok
		}
		if !authorization(overlap, "fixture", signer) || !authorization(overlap, "next", next) {
			t.Fatal("both service signers must be accepted during verifier overlap")
		}
		if authorization(retired, "fixture", signer) || !authorization(retired, "next", next) {
			t.Fatal("retired verifier did not stop the old signer or incorrectly stopped the new signer")
		}
	})
	record := httptest.NewRecorder()
	(api{publicV2API: true, publicProjectAPI: true}).routes().ServeHTTP(record, studioSignedRequest(t, base, signer))
	if record.Code != http.StatusNotFound {
		t.Fatalf("public mux exposed Studio: %d", record.Code)
	}
}

func TestDashboardStudioCanonicalScopedAdmissionAndSignedRetry(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := pool.Exec(ctx, `
			DROP TRIGGER recovery_notice_sequences_delivery_login ON hookstride_data.recovery_notice_sequences;
			DROP TRIGGER recovery_notices_delivery_login ON hookstride_data.recovery_notices;
			DROP TRIGGER circuits_delivery_login ON hookstride_data.destination_circuits;
			DROP TRIGGER dispatch_limits_delivery_login ON hookstride_data.destination_dispatch_limits;
			DROP TRIGGER permits_delivery_login ON hookstride_data.destination_permits;
			DROP TRIGGER destination_publisher_login ON hookstride_data.destination_delivery;
			DROP TRIGGER event_delivery_login ON hookstride_data.events;
			DROP TRIGGER attempt_delivery_login ON hookstride_data.delivery_attempts;
			DROP TRIGGER outbox_delivery_claim_login ON hookstride_data.delivery_outbox;
			DROP TRIGGER projects_delivery_authority_guard ON hookstride_data.projects;
			DROP FUNCTION hookstride_data.check_delivery_claim_login();
			DROP FUNCTION hookstride_data.check_delivery_authority_change();
			DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid,name,name,bigint);
			DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(uuid,name,name,uuid,uuid,bigint,uuid);
			DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(uuid,name,name,bigint,uuid,uuid,bigint,uuid);
			DROP TABLE hookstride_data.compatible_delivery_logins;
			ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope,
			  DROP COLUMN delivery_authority_allocation_id,DROP COLUMN delivery_authority_grant_epoch,
			  DROP COLUMN delivery_authority_handoff_epoch,DROP COLUMN delivery_authority_epoch,
			  DROP COLUMN delivery_publisher_login,DROP COLUMN delivery_authority_login;`, pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Error(err)
		}
	})
	owner, foreign := seedTenant(t, ctx, pool, 8), seedTenant(t, ctx, pool, 8)
	exec(`INSERT INTO hookstride_data.workspace_intake_grants
		(workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
		VALUES($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,3,0,
		clock_timestamp()+interval '1 hour',$2,1)`, studioFixtureWorkspace, studioFixtureGrant)
	exec(`INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)`, owner.project, studioFixtureWorkspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) VALUES($1,$2)`, studioFixtureGrant, owner.project)
	exec(`UPDATE hookstride_data.projects SET delivery_authority_login=current_user::regrole::oid,
		delivery_publisher_login=current_user::regrole::oid,delivery_authority_epoch=1,delivery_authority_allocation_id=$2,
		delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=$3,config_generation=1,
		config_expires_at=clock_timestamp()+interval '1 hour' WHERE id=$1`, owner.project, studioFixtureGrant, studioFixtureHandoff)
	t.Cleanup(func() {
		c, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := pool.Exec(c, `
			DELETE FROM hookstride_data.workspace_intake_grant_projects WHERE allocation_id=$1;
			DELETE FROM hookstride_data.workspace_intake_projects WHERE workspace_id=$2;
			DELETE FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1;
		`, pgx.QueryExecModeSimpleProtocol, studioFixtureGrant, studioFixtureWorkspace)
		if err != nil {
			t.Error(err)
		}
	})
	workerConfig := pool.Config().Copy()
	workerConfig.ConnConfig.RuntimeParams["hookstride.delivery_epoch"] = "1"
	workerPool, err := pgxpool.NewWithConfig(ctx, workerConfig)
	if err != nil {
		t.Fatal(err)
	}
	defer workerPool.Close()
	store := postgresStore{pool}
	signer := studioFixtureSigner()
	admission := newProjectAdmission(4, 8, store.resolveAdmissionProject)
	apiInstance := api{admission: admission, writes: newGroupedIntake(store), publicV2API: true}
	private := apiInstance.dashboardStudioRoutes(map[string]ed25519.PublicKey{"fixture": signer.Public().(ed25519.PublicKey)}, store.resolveDashboardStudio)
	scope := dashboardStudioScope{Project: owner.project, Workspace: studioFixtureWorkspace, Destination: owner.endpoints[0], Handoff: studioFixtureHandoff}
	send := func(cmd dashboardStudioCommand) *httptest.ResponseRecorder {
		resp := httptest.NewRecorder()
		private.ServeHTTP(resp, studioSignedRequest(t, cmd, signer))
		return resp
	}
	assertStatus := func(want int, resp *httptest.ResponseRecorder) {
		t.Helper()
		if resp.Code != want {
			t.Fatalf("got %d want %d: %s", resp.Code, want, resp.Body)
		}
	}
	capability := send(studioFixtureCommand(scope, "capability", "", ""))
	assertStatus(200, capability)
	var cap struct {
		Generation int64 `json:"generation"`
	}
	if err := json.Unmarshal(capability.Body.Bytes(), &cap); err != nil || cap.Generation != 1 {
		t.Fatalf("missing generation: %v %s", err, capability.Body)
	}
	scope.Generation = cap.Generation
	const payload = `{"amount":9007199254740993,"stage":"live"}`
	command := studioFixtureCommand(scope, "dispatch", studioFixtureRequest, payload)
	wrongScope := command
	wrongScope.Workspace = studioFixtureGrant
	assertStatus(401, send(wrongScope))
	wrongScope = command
	wrongScope.Destination = foreign.endpoints[0]
	assertStatus(401, send(wrongScope))
	wrongScope = command
	wrongScope.Generation++
	assertStatus(401, send(wrongScope))
	wrongScope = command
	wrongScope.Handoff = studioFixtureGrant
	assertStatus(401, send(wrongScope))
	got := send(command)
	assertStatus(201, got)
	var receipt struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(got.Body.Bytes(), &receipt); err != nil || !uuidPattern.MatchString(receipt.ID) {
		t.Fatalf("bad event receipt %v", err)
	}
	// A legacy keyed retry before/after rollout uses the same receipt and
	// must not write another event or reserve a second allowance unit.
	oldBody, _ := json.Marshal(delivery{Endpoint: scope.Destination, Type: command.EventType, Payload: json.RawMessage(payload)})
	oldRequest := httptest.NewRequest("POST", "/api/v2/events/", bytes.NewReader(oldBody))
	oldRequest.Header.Set("Authorization", "Bearer "+owner.key)
	oldRequest.Header.Set("Idempotency-Key", dashboardStudioReceiptPrefix+studioFixtureRequest)
	oldReceipt := httptest.NewRecorder()
	apiInstance.routes().ServeHTTP(oldReceipt, oldRequest)
	assertStatus(200, oldReceipt)
	if !strings.Contains(oldReceipt.Body.String(), receipt.ID) {
		t.Fatal("keyed retry created a different receipt")
	}
	assertStatus(409, send(studioFixtureCommand(scope, "dispatch", studioFixtureRequest, `{"stage":"different"}`)))
	var pending sync.WaitGroup
	results := make(chan *httptest.ResponseRecorder, 3)
	for range 3 {
		pending.Go(func() { results <- send(command) })
	}
	pending.Wait()
	close(results)
	for response := range results {
		if response.Code == http.StatusServiceUnavailable {
			// Bounded admission may decline an overlapping authorization;
			// a retry of the same UUID still cannot publish or charge twice.
			response = send(command)
		}
		assertStatus(200, response)
		if !strings.Contains(response.Body.String(), receipt.ID) {
			t.Fatal("retry changed event")
		}
	}
	var consumed, count int
	if err := pool.QueryRow(ctx, `SELECT consumed,(SELECT count(*) FROM hookstride_data.events WHERE project_id=$2)
		FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1`, studioFixtureGrant, owner.project).Scan(&consumed, &count); err != nil || consumed != 1 || count != 1 {
		t.Fatalf("expected exactly one funded event: used=%d count=%d err=%v", consumed, count, err)
	}
	var received atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyStudioFixtureReceiver(t, r, receipt.ID, scope.Destination, command.EventType, payload)
		if received.Add(1) == 1 {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: postgresStore{workerPool}, target: deliveryTarget{
		scope: destinationScope{scope.Project, scope.Destination}, url: receiver.URL, secret: []byte("signed-studio-fixture"),
	}, client: receiver.Client()}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, receipt.ID, 1, 503, "retry", "pending")
	makeDue(t, ctx, workerPool, receipt.ID)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, receipt.ID, 2, 204, "delivered", "delivered")
	if received.Load() != 2 {
		t.Fatalf("expected two real signed receiver attempts, got %d", received.Load())
	}
	// Quick Test is the same real funded route, but neither a signed
	// arbitrary payload nor another debit for the old quick UUID is allowed.
	assertStatus(401, send(studioFixtureCommand(scope, "quick", studioFixtureSecond, payload)))
	quick := studioFixtureCommand(scope, "quick", studioFixtureSecond, dashboardQuickPayload)
	quickResponse := send(quick)
	assertStatus(201, quickResponse)
	var quickReceipt struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(quickResponse.Body.Bytes(), &quickReceipt); err != nil || !uuidPattern.MatchString(quickReceipt.ID) {
		t.Fatalf("bad quick receipt %v", err)
	}
	quickOld, _ := json.Marshal(delivery{Endpoint: scope.Destination, Type: dashboardQuickEventType, Payload: json.RawMessage(dashboardQuickPayload)})
	keyedQuick := func(version, requestID string) *httptest.ResponseRecorder {
		rec := httptest.NewRecorder()
		req := httptest.NewRequest("POST", "/api/"+version+"/events/", bytes.NewReader(quickOld))
		req.Header.Set("Authorization", "Bearer "+owner.key)
		req.Header.Set("Idempotency-Key", dashboardQuickReceiptPrefix+requestID)
		apiInstance.routes().ServeHTTP(rec, req)
		return rec
	}
	quickID := func(rec *httptest.ResponseRecorder) string {
		var receipt struct {
			ID string `json:"id"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &receipt); err != nil || !uuidPattern.MatchString(receipt.ID) {
			t.Fatalf("invalid quick receipt %q error=%v", rec.Body.String(), err)
		}
		return receipt.ID
	}
	for _, version := range []string{"v1", "v2"} {
		prior := keyedQuick(version, studioFixtureSecond)
		assertStatus(200, prior)
		if quickID(prior) != quickReceipt.ID {
			t.Fatal("keyed retry changed the native quick event")
		}
	}

	// The actual keyed compatibility upgrade starts with an old v1 commit,
	// retries through canonical v2, and can later resume through native Quick.
	// All three responses must name one durable acceptance, not three debits.
	legacy := keyedQuick("v1", studioFixtureLegacy)
	assertStatus(201, legacy)
	v2Retry := keyedQuick("v2", studioFixtureLegacy)
	assertStatus(200, v2Retry)
	nativeRetry := send(studioFixtureCommand(scope, "quick", studioFixtureLegacy, dashboardQuickPayload))
	assertStatus(200, nativeRetry)
	if quickID(legacy) != quickID(v2Retry) || quickID(legacy) != quickID(nativeRetry) {
		t.Fatal("v1, canonical v2 and native quick disagreed on the event")
	}
	assertStatus(429, send(studioFixtureCommand(scope, "dispatch", studioFixtureSecond, payload)))
	if err := pool.QueryRow(ctx, `SELECT consumed,(SELECT count(*) FROM hookstride_data.events WHERE project_id=$2)
		FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1`, studioFixtureGrant, owner.project).Scan(&consumed, &count); err != nil || consumed != 3 || count != 3 {
		t.Fatalf("expected precisely three funded live events: used=%d count=%d err=%v", consumed, count, err)
	}
	exec("UPDATE hookstride_data.projects SET config_generation=2 WHERE id=$1", owner.project)
	assertStatus(401, send(studioFixtureCommand(scope, "dispatch", studioFixtureSecond, payload)))
}

func verifyStudioFixtureReceiver(t *testing.T, r *http.Request, eventID, destination, eventType, payload string) {
	t.Helper()
	body, err := io.ReadAll(io.LimitReader(r.Body, 8192))
	stamp := r.Header.Get("X-Webhook-Timestamp")
	seconds, stampErr := strconv.ParseInt(stamp, 10, 64)
	want := hmac.New(sha256.New, []byte("signed-studio-fixture"))
	want.Write([]byte(stamp + "."))
	want.Write(body)
	var envelope struct {
		ID   string
		Type string
		Data json.RawMessage
	}
	if err != nil || stampErr != nil || time.Since(time.Unix(seconds, 0)).Abs() > time.Minute ||
		json.Unmarshal(body, &envelope) != nil || envelope.ID != eventID || envelope.Type != eventType ||
		r.Header.Get("X-Webhook-Id") != eventID || r.Header.Get("X-Webhook-Destination") != destination ||
		r.Header.Get("X-Webhook-Event") != eventType ||
		!hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(want.Sum(nil)))) {
		t.Error("receiver could not verify the scoped signed Studio event")
		return
	}
	canonical, canonicalErr := canonicalPayload(envelope.Data)
	expected, expectedErr := canonicalPayload(json.RawMessage(payload))
	if canonicalErr != nil || expectedErr != nil || !bytes.Equal(canonical, expected) {
		t.Error("receiver did not receive the authorized JSON payload")
	}
}

func TestStudioVerificationKeyTransport(t *testing.T) {
	public := studioFixtureSigner().Public().(ed25519.PublicKey)
	key := base64.RawURLEncoding.EncodeToString(public)
	canonical := `{"dev-1":"` + key + `"}`
	for _, raw := range []string{canonical, "'" + canonical + "'", strconv.Quote(canonical), strings.ReplaceAll(canonical, `"`, `\"`), "dev-1:" + key, "{dev-1: " + key + "}"} {
		keys, err := studioVerificationKeys(raw)
		if err != nil || len(keys) != 1 || !bytes.Equal(keys["dev-1"], public) {
			t.Fatal("valid deployment representation did not preserve the scoped key")
		}
	}
	for _, raw := range []string{key, "{}", "{dev-1:" + key, "dev-1:" + key + "=", "dev-1:" + key + ",other:" + key, "BAD:" + key, "dev-1:short"} {
		if _, err := studioVerificationKeys(raw); err == nil || strings.Contains(err.Error(), key) {
			t.Fatal("invalid deployment representation accepted or logged")
		}
	}
}
