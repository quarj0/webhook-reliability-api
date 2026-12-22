package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

func TestReceiverDispositionRequiresCurrentScopedHoldAndPreservesCharge(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 20)
	workspace := seedCreditHoldWorkspace(t, ctx, pool, 12, 20, tenant)
	handoff := dispatchFixtureAuthority(t, ctx, pool, tenant)
	destination := tenant.endpoints[0]
	store := postgresStore{pool}
	var atOriginal, atNew atomic.Int64
	var retargetID string
	var originalWireBody []byte
	var bodyMu sync.Mutex
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Webhook-Id") != retargetID || r.Header.Get("X-Webhook-Destination") != destination ||
			r.Header.Get("X-Webhook-Signature") == "" {
			t.Error("receiver observed unexpected event identity or no signature")
			w.WriteHeader(400)
			return
		}
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error("failed to read signed fixture body")
			w.WriteHeader(400)
			return
		}
		bodyMu.Lock()
		defer bodyMu.Unlock()
		switch r.URL.Path {
		case "/before":
			originalWireBody = append([]byte(nil), body...)
			atOriginal.Add(1)
			w.WriteHeader(http.StatusInternalServerError)
		case "/after":
			if len(originalWireBody) == 0 || !bytes.Equal(body, originalWireBody) {
				t.Error("explicit disposition changed the signed wire body")
			}
			atNew.Add(1)
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Error("unexpected receiver path")
			w.WriteHeader(404)
		}
	}))
	defer receiver.Close()
	originalURL, currentURL := receiver.URL+"/before", receiver.URL+"/after"
	setReceiver := func(url string) {
		dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destinations SET retry_receiver_sha256=$3
			WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, destination, retryFixtureHash(url))
	}
	setReceiver(originalURL)
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery_policies
		(project_id,destination_id,handoff_epoch,revision,retry_policy)
		VALUES($1::uuid,$2::uuid,$3::uuid,3,'{"mode":"extended"}')`, tenant.project, destination, handoff)
	retargetID = seedDelivery(t, ctx, store, tenant)
	worker := func(url string) deliveryWorker {
		return deliveryWorker{store: store, managedDispatchPolicy: true,
			target: deliveryTarget{scope: destinationScope{project: tenant.project}}, client: receiver.Client(),
			resolveTarget: func(job deliveryJob) (deliveryTarget, error) {
				return deliveryTarget{scope: destinationScope{tenant.project, job.destination},
					url: url, secret: []byte("disposable-control-plane-test")}, nil
			}}
	}
	runClaim(t, ctx, worker(originalURL), true)
	discardID := seedDelivery(t, ctx, store, tenant) // No original send and no frozen wire contract.
	setReceiver(currentURL)
	setReceiver(currentURL) // Ordinary refresh/credential rotation is not a receiver change.
	var currentRevision int64
	if err := pool.QueryRow(ctx, `SELECT retry_receiver_generation FROM hookstride_data.destinations
		WHERE project_id=$1::uuid AND id=$2::uuid`, tenant.project, destination).Scan(&currentRevision); err != nil || currentRevision != 2 {
		t.Fatalf("receiver generation is not stable across re-publication: %d %v", currentRevision, err)
	}
	makeDue(t, ctx, pool, retargetID)
	runClaim(t, ctx, worker(currentURL), true)
	runClaim(t, ctx, worker(currentURL), true)
	if atOriginal.Load() != 1 || atNew.Load() != 0 {
		t.Fatal("identity change sent a delivery without explicit disposition")
	}
	var chargeBefore int
	var originalPayload, originalRetry []byte
	var originalReceiver string
	if err := pool.QueryRow(ctx, `SELECT payload,retry_snapshot,encode(retry_receiver_sha256,'hex'),
		(SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$2::uuid)
		FROM hookstride_data.events WHERE id=$1::uuid`, retargetID, workspace).Scan(
		&originalPayload, &originalRetry, &originalReceiver, &chargeBefore); err != nil {
		t.Fatal(err)
	}
	marker := retryFixtureHash(currentURL)
	token := "whdr_" + strings.Repeat("a", 64)
	digest := sha256.Sum256([]byte(token + "\x00" + tenant.project))
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest)
		VALUES($1::uuid,$2)`, tenant.project, digest[:])
	h := (api{publicV2API: true, destinationHealthReader: store}).routes()
	read := func(event, header string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodGet,
			"/internal/v2/history/destinations/"+destination+"/held-events/"+event+"/receiver-disposition/", nil)
		req.Header.Set("X-Hookstride-Project", tenant.project)
		req.Header.Set("X-Hookstride-Configured-Receiver", hex.EncodeToString(marker))
		if header != "" {
			req.Header.Set("Authorization", "Bearer "+header)
		}
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}
	if r := read(retargetID, ""); r.Code != 401 {
		t.Fatalf("anonymous read %d", r.Code)
	}
	if r := read(retargetID, tenant.key); r.Code != 401 {
		t.Fatalf("project key read the disposition capability: %d", r.Code)
	}
	var observed receiverDispositionSnapshot
	if r := read(retargetID, token); r.Code != 200 || json.Unmarshal(r.Body.Bytes(), &observed) != nil ||
		!observed.WireContract || !observed.MatchesConfigured || observed.Generation != 2 {
		t.Fatalf("missing scoped receiver proof: %d %s", r.Code, r.Body.String())
	}
	if r := read(discardID, token); r.Code != 200 || json.Unmarshal(r.Body.Bytes(), &observed) != nil || observed.WireContract {
		t.Fatalf("never-attempted event incorrectly proved a wire contract: %d %s", r.Code, r.Body.String())
	}
	requestID := func() string {
		var id string
		if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text").Scan(&id); err != nil {
			t.Fatal(err)
		}
		return id
	}
	apply := func(event, request, action, ws string, generation int64) (string, error) {
		var result string
		err := pool.QueryRow(ctx, `SELECT hookstride_data.apply_receiver_disposition(
			$1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6::uuid,$7,$8,$9,'signed',
            clock_timestamp()+interval '2 minutes')`,
			tenant.project, ws, handoff, destination, event, request, action, generation, marker).Scan(&result)
		return result, err
	}
	must := func(event, request, action, ws string, generation int64, want string) {
		t.Helper()
		if state, err := apply(event, request, action, ws, generation); err != nil || state != want {
			t.Fatalf("%s -> %s want %s: %v", action, state, want, err)
		}
	}
	// A pre-disposition R3 worker knows frozen retries but not receiver
	// generations. Its former compatibility markers cannot lease this row.
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, `SELECT set_config('hookstride.dispatch_policy_contract','1',true),
		set_config('hookstride.retry_snapshot_contract','1',true)`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, `UPDATE hookstride_data.delivery_outbox
		SET lease_token=gen_random_uuid() WHERE event_id=$1::uuid`, retargetID); !claimAuthoritySQLState(err, "55000") {
		t.Fatalf("old R3 worker acquired revision-bound lease: %v", err)
	}
	_ = tx.Rollback(ctx)
	one, two := requestID(), requestID()
	must(retargetID, one, "retarget", workspace, 1, "receiver_changed")
	must(retargetID, one, "retarget", requestID(), 2, "scope_changed")
	must(discardID, one, "retarget", workspace, 2, "wire_contract_unproven")
	var expired string
	if err := pool.QueryRow(ctx, `SELECT hookstride_data.apply_receiver_disposition(
		$1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6::uuid,'discard',$7,$8,'signed',
		clock_timestamp() - interval '1 second')`, tenant.project, workspace, handoff, destination,
		discardID, one, currentRevision, marker).Scan(&expired); err != nil || expired != "confirmation_expired" {
		t.Fatalf("expired confirmation was not fenced: %q %v", expired, err)
	}
	makeDue(t, ctx, pool, retargetID)
	old := managedClaim(t, ctx, store, tenant)
	if old == nil || old.id != retargetID {
		t.Fatal("could not take live synthetic lease")
	}
	must(retargetID, one, "retarget", workspace, 2, "busy")
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.delivery_outbox SET available_at=clock_timestamp()-interval '1 second'
		WHERE event_id=$1::uuid AND lease_token=$2::uuid`, retargetID, old.lease)
	var wg sync.WaitGroup
	var outcomes [2]string
	var errs [2]error
	for i, id := range []string{one, two} {
		wg.Go(func() { outcomes[i], errs[i] = apply(retargetID, id, "retarget", workspace, 2) })
	}
	wg.Wait()
	if errs[0] != nil || errs[1] != nil || (outcomes[0] == "applied") == (outcomes[1] == "applied") {
		t.Fatalf("concurrent dispositions: %v %v", outcomes, errs)
	}
	winner := one
	if outcomes[1] == "applied" {
		winner = two
	}
	must(retargetID, winner, "retarget", workspace, 2, "applied")
	must(retargetID, winner, "discard", workspace, 2, "conflict")
	if wrote, err := store.finishDelivery(ctx, *old, deliveryResult{outcome: "delivered"}); err != nil || wrote {
		t.Fatalf("old worker was able to alter retargeted state: %t %v", wrote, err)
	}
	runClaim(t, ctx, worker(currentURL), true)
	must(discardID, one, "discard", workspace, 2, "applied")
	must(discardID, one, "discard", workspace, 2, "applied")
	var chargeAfter, realAttempts, discardedAttempts int
	var payload, retry []byte
	var fingerprint, discardedReason string
	err = pool.QueryRow(ctx, `SELECT e.payload,e.retry_snapshot,encode(e.retry_receiver_sha256,'hex'),
		(SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$2::uuid),
		(SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=e.id),
		(SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=$3::uuid),
		(SELECT terminal_reason FROM hookstride_data.events WHERE id=$3::uuid)
		FROM hookstride_data.events e WHERE e.id=$1::uuid`, retargetID, workspace, discardID).Scan(
		&payload, &retry, &fingerprint, &chargeAfter, &realAttempts, &discardedAttempts, &discardedReason)
	if err != nil || string(payload) != string(originalPayload) || string(retry) != string(originalRetry) ||
		fingerprint != originalReceiver || chargeAfter != chargeBefore || realAttempts != 2 || discardedAttempts != 0 ||
		discardedReason != "receiver_change_discarded" || atNew.Load() != 1 {
		t.Fatalf("disposition changed immutable data, attempts or billing: attempts=%d/%d charge=%d→%d reason=%q %v",
			realAttempts, discardedAttempts, chargeBefore, chargeAfter, discardedReason, err)
	}
}
