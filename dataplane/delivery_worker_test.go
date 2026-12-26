package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestDeliveryIsolatedDuringStalledReceiver(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	slow := seedTenant(t, ctx, pool, 10)
	fast := seedTenant(t, ctx, pool, 10)
	slowID := seedDelivery(t, ctx, store, slow)
	fastID := seedDelivery(t, ctx, store, fast)

	stalled := make(chan struct{})
	release := make(chan struct{})
	unblock := sync.OnceFunc(func() { close(release) })
	var slowCalls atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/slow" {
			verifyReceiverSignature(t, r, "slow-fixture-secret", slowID, slow.endpoints[0])
			if slowCalls.Add(1) == 1 {
				close(stalled)
				select {
				case <-release:
				case <-r.Context().Done():
				}
				w.Header().Set("Retry-After", "60")
				w.WriteHeader(http.StatusTooManyRequests)
				return
			}
		} else {
			verifyReceiverSignature(t, r, "fast-fixture-secret", fastID, fast.endpoints[0])
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	defer unblock()

	slowWorker := deliveryWorker{store: store, target: deliveryTarget{
		scope: destinationScope{slow.project, slow.endpoints[0]}, url: receiver.URL + "/slow", secret: []byte("slow-fixture-secret"),
	}, client: receiver.Client()}
	fastWorker := deliveryWorker{store: store, target: deliveryTarget{
		scope: destinationScope{fast.project, fast.endpoints[0]}, url: receiver.URL + "/fast", secret: []byte("fast-fixture-secret"),
	}, client: receiver.Client()}

	runCtx, stop := context.WithCancel(ctx)
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		slowWorker.run(runCtx, deliveryParallelism)
	}()
	defer func() {
		stop()
		unblock()
		<-stopped
	}()
	select {
	case <-stalled:
	case <-ctx.Done():
		t.Fatal("slow receiver never started")
	}

	runClaim(t, ctx, fastWorker, true)
	checkAttempt(t, ctx, pool, fastID, 1, http.StatusNoContent, "delivered", "delivered")
	runClaim(t, ctx, slowWorker, false) // The first claimant still owns the in-flight delivery.
	unblock()
	waitForStatus(t, ctx, pool, slowID, "pending")
	stop()
	<-stopped
	checkAttempt(t, ctx, pool, slowID, 1, http.StatusTooManyRequests, "retry", "pending")
	var remaining float64
	if err := pool.QueryRow(ctx, `
		SELECT EXTRACT(EPOCH FROM (available_at-clock_timestamp()))::double precision
		FROM hookstride_data.delivery_outbox WHERE event_id=$1::uuid`, slowID).Scan(&remaining); err != nil || remaining < 55 || remaining > 60 {
		t.Fatalf("retry scheduled in %.2f seconds, expected Retry-After of 60 seconds: %v", remaining, err)
	}
	runClaim(t, ctx, slowWorker, false)
	makeDue(t, ctx, pool, slowID)
	runClaim(t, ctx, slowWorker, true)
	checkAttempt(t, ctx, pool, slowID, 2, http.StatusNoContent, "delivered", "delivered")
	runClaim(t, ctx, slowWorker, false)
}

func TestDeliveryLeaseRecoveryAfterUnrecordedSuccess(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	id := seedDelivery(t, ctx, store, tenant)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	var receipts atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-secret", id, scope.destination)
		receipts.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: scope, url: receiver.URL, secret: []byte("fixture-secret")}, client: receiver.Client()}

	old, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || old == nil {
		t.Fatalf("initial claim unavailable: %v", err)
	}
	outcome, err := worker.dispatch(ctx, *old, time.Now())
	if err != nil || outcome.outcome != "delivered" {
		t.Fatalf("receiver did not acknowledge the initial call: %v", err)
	}

	// Simulate death after the receiver accepted but before the worker persisted
	// its result. Advance the lease deadline directly to avoid a 30s sleep.
	runClaim(t, ctx, worker, false)
	makeDue(t, ctx, pool, id)
	if ok, err := store.prepareDeliveryLease(ctx, scope, *old); err != nil || ok {
		t.Fatalf("expired token revived before reclaim: renewed=%v err=%v", ok, err)
	}
	if _, err := worker.dispatch(ctx, *old, time.Now()); !errors.Is(err, errDeliveryLeaseLost) || receipts.Load() != 1 {
		t.Fatalf("expired owner dispatched before recovery: receipts=%d err=%v", receipts.Load(), err)
	}
	// Even before reclamation, a paused worker no longer owns an expired lease.
	if written, err := store.finishDelivery(ctx, *old, outcome); written || err != nil {
		t.Fatalf("expired claimant completed before recovery: written=%v err=%v", written, err)
	}
	replacement, err := store.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || replacement == nil || replacement.lease == old.lease || replacement.attempt != old.attempt || !replacement.reclaimed {
		t.Fatalf("expired lease was not recovered: %v", err)
	}
	if written, err := store.finishDelivery(ctx, *old, outcome); written || err != nil {
		t.Fatalf("old claimant overwrote replacement: written=%v err=%v", written, err)
	}
	if _, err := worker.dispatch(ctx, *old, time.Now()); !errors.Is(err, errDeliveryLeaseLost) || receipts.Load() != 1 {
		t.Fatalf("superseded owner dispatched: receipts=%d err=%v", receipts.Load(), err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.delivery_outbox SET available_at=clock_timestamp()+interval '3 seconds' WHERE event_id=$1::uuid", id); err != nil {
		t.Fatal(err)
	}
	if ok, err := store.prepareDeliveryLease(ctx, destinationScope{tenant.project, "11111111-1111-4111-8111-111111111111"}, *replacement); ok || err != nil {
		t.Fatalf("foreign destination renewed: %v %v", ok, err)
	}
	if _, err := worker.dispatch(ctx, *replacement, time.Now()); !errors.Is(err, errDeliveryLeaseLost) || receipts.Load() != 1 {
		t.Fatalf("short lease reached receiver: receipts=%d err=%v", receipts.Load(), err)
	}
	if ok, err := store.prepareDeliveryLease(ctx, scope, *replacement); !ok || err != nil {
		t.Fatalf("live lease did not renew: %v %v", ok, err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1::uuid AND id=$2::uuid", scope.project, scope.destination); err != nil {
		t.Fatal(err)
	}
	if _, err := worker.dispatch(ctx, *replacement, time.Now()); !errors.Is(err, errDeliveryLeaseLost) || receipts.Load() != 1 {
		t.Fatalf("paused destination reached receiver: receipts=%d err=%v", receipts.Load(), err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destinations SET active=true WHERE project_id=$1::uuid AND id=$2::uuid", scope.project, scope.destination); err != nil {
		t.Fatal(err)
	}
	result, err := worker.dispatch(ctx, *replacement, time.Now())
	if err != nil {
		t.Fatal(err)
	}
	if wrote, err := store.finishDelivery(ctx, *replacement, result); !wrote || err != nil {
		t.Fatalf("recovered claimant could not persist result: %v", err)
	}
	if receipts.Load() != 2 {
		t.Fatalf("at-least-once receipt count = %d, want 2 deliveries of the same ID", receipts.Load())
	}
	checkAttempt(t, ctx, pool, id, 1, 204, "delivered", "delivered")
	runClaim(t, ctx, worker, false)
}

func TestDeliveryTimeoutHasNoReceiverResponseSample(t *testing.T) {
	release := make(chan struct{})
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		select {
		case <-r.Context().Done():
		case <-release:
		}
	}))
	defer receiver.Close()
	defer close(release)
	worker := deliveryWorker{dispatchLeaseCheck: func(context.Context, destinationScope, deliveryJob) (bool, error) {
		return true, nil // This unit test isolates transport timing from the real DB lease fixture.
	}, target: deliveryTarget{
		scope: destinationScope{destination: "destination-fixture"}, url: receiver.URL, secret: []byte("fixture-secret"),
	}, client: receiver.Client()}

	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	start := time.Now()
	result, err := worker.dispatch(ctx, deliveryJob{
		id: "event-fixture", eventType: "booking.confirmed", createdAt: start,
		payload: json.RawMessage(`null`), attempt: 1,
	}, start)
	if err != nil || result.outcome != "retry" || result.status != nil ||
		result.receiverResponseUS != nil || result.failureType != "transport_or_unknown" {
		t.Fatalf("timeout should be retried with no response measurement: %+v %v", result, err)
	}
}

func verifyReceiverSignature(t *testing.T, r *http.Request, secret, eventID, destination string) {
	t.Helper()
	body, err := io.ReadAll(io.LimitReader(r.Body, 8192))
	stamp := r.Header.Get("X-Webhook-Timestamp")
	seconds, stampErr := strconv.ParseInt(stamp, 10, 64)
	want := hmac.New(sha256.New, []byte(secret))
	want.Write([]byte(stamp + "."))
	want.Write(body)
	var envelope struct {
		ID        string
		Type      string
		CreatedAt time.Time `json:"created_at"`
		Data      struct{ Sequence int }
	}
	if err != nil || stampErr != nil || time.Since(time.Unix(seconds, 0)).Abs() > time.Minute ||
		json.Unmarshal(body, &envelope) != nil || envelope.ID != eventID ||
		envelope.Type != "booking.confirmed" || envelope.CreatedAt.IsZero() || envelope.Data.Sequence != 1 ||
		r.Header.Get("X-Webhook-Id") != eventID || r.Header.Get("X-Webhook-Destination") != destination ||
		r.Header.Get("X-Webhook-Event") != envelope.Type ||
		!hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(want.Sum(nil)))) {
		t.Error("receiver could not verify the signed Hookstride event")
	}
}

func TestDeliveryWorkerPollsExpiredLeaseWithoutWakeup(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	id := seedDelivery(t, ctx, store, tenant)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}
	abandoned, err := store.claimDelivery(ctx, scope, 300*time.Millisecond)
	if err != nil || abandoned == nil {
		t.Fatalf("could not create abandoned claim: %v", err)
	}

	var received atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-secret", id, scope.destination)
		received.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: scope, url: receiver.URL, secret: []byte("fixture-secret")}, client: receiver.Client()}

	// Start the worker with no broker, injected wakeup, or forced expiry. Its
	// normal poll should reclaim this event as soon as the lease expires.
	workerCtx, stop := context.WithCancel(ctx)
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		worker.run(workerCtx, deliveryParallelism)
	}()
	defer func() {
		stop()
		<-stopped
	}()

	waitForStatus(t, ctx, pool, id, "delivered")
	checkAttempt(t, ctx, pool, id, 1, http.StatusNoContent, "delivered", "delivered")
	if received.Load() != 1 {
		t.Fatalf("receiver got %d deliveries for one abandoned claim", received.Load())
	}
}

func TestDeliveryProxyOutageLeavesRetryBudgetIntact(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	id := seedDelivery(t, ctx, store, tenant)
	scope := destinationScope{tenant.project, tenant.endpoints[0]}

	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect || r.Host != "receiver.invalid:443" {
			t.Errorf("unexpected request to the filtering proxy: %s %s", r.Method, r.Host)
		}
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer proxy.Close()
	proxyURL, err := url.Parse(proxy.URL)
	if err != nil {
		t.Fatal(err)
	}
	client := syntheticReceiverClient(proxyURL)
	defer client.CloseIdleConnections()

	target := deliveryTarget{scope: scope, url: "https://receiver.invalid/", secret: []byte("fixture-secret")}
	worker := deliveryWorker{store: store, target: target, client: client}
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, false)

	var state string
	var completed, attempts int
	var deferred bool
	err = pool.QueryRow(ctx, `
		SELECT e.status, o.completed_attempts, o.lease_token IS NULL AND o.available_at > now(),
		       (SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=e.id)
		FROM hookstride_data.events e JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
		WHERE e.id=$1::uuid`, id).Scan(&state, &completed, &deferred, &attempts)
	if err != nil || state != "pending" || !deferred || completed != 0 || attempts != 0 {
		t.Fatalf("proxy outage changed the budget or left a live lease: %s %d %v %d %v",
			state, completed, deferred, attempts, err)
	}

	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-secret", id, scope.destination)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	worker.target.url = receiver.URL
	worker.client = receiver.Client()
	makeDue(t, ctx, pool, id)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, pool, id, 1, http.StatusNoContent, "delivered", "delivered")
}

func TestDeliveryAttemptEvidenceRealHTTPS(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	id := seedDelivery(t, ctx, store, tenant)
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyReceiverSignature(t, r, "fixture-only-hmac", id, tenant.endpoints[0])
		if r.Header.Get("Authorization") != "Bearer fixture-only-auth" {
			t.Error("missing auth")
		}
		w.Header().Set("Set-Cookie", "private=do-not-retain")
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("{}"))
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{
		scope: destinationScope{tenant.project, tenant.endpoints[0]}, url: receiver.URL,
		secret: []byte("fixture-only-hmac"), authMode: "bearer", credential: "fixture-only-auth",
	}, client: receiver.Client()}
	runClaim(t, ctx, worker, true)
	var duration, connect, tls int64
	var protocol, evidence, responseEvidence string
	err := pool.QueryRow(ctx, `SELECT dispatch_duration_us,observed_connect_us,observed_tls_us,request_signing_protocol,request_header_evidence::text,response_header_evidence::text FROM hookstride_data.delivery_attempts WHERE event_id=$1::uuid`, id).Scan(&duration, &connect, &tls, &protocol, &evidence, &responseEvidence)
	if err != nil {
		t.Fatal(err)
	}
	if duration < 0 || connect < 0 || tls < 0 || protocol != "hookstride_hmac" {
		t.Fatalf("invalid observed evidence %d/%d/%d %s", duration, connect, tls, protocol)
	}
	var headers, receiverHeaders map[string]string
	if err = json.Unmarshal([]byte(evidence), &headers); err != nil {
		t.Fatal(err)
	}
	if headers["Authorization"] != "[REDACTED]" || headers["X-Webhook-Signature"] != "[REDACTED]" || headers["X-Webhook-Id"] != id {
		t.Fatalf("incorrect safe headers %v", headers)
	}
	if err = json.Unmarshal([]byte(responseEvidence), &receiverHeaders); err != nil || receiverHeaders["Content-Type"] != "application/json" {
		t.Fatalf("wrong receiver metadata %v %v", receiverHeaders, err)
	}
	for _, secret := range []string{"fixture-only-hmac", "fixture-only-auth", "do-not-retain"} {
		if strings.Contains(evidence+responseEvidence, secret) {
			t.Fatal("secret in attempt evidence")
		}
	}
	raw, err := store.lookup(ctx, sha256.Sum256([]byte(tenant.key)), id)
	if err != nil {
		t.Fatal(err)
	}
	var detail map[string]any
	if err = json.Unmarshal(raw, &detail); err != nil {
		t.Fatal(err)
	}
	attempts := detail["attempts"].([]any)
	attempt := attempts[0].(map[string]any)
	if attempt["request_signing_protocol"] != "hookstride_hmac" || attempt["observed_tls_ms"] == nil || attempt["duration_ms"] == nil {
		t.Fatalf("missing durable detail evidence %+v", attempt)
	}
	if strings.Contains(string(raw), "fixture-only-auth") || strings.Contains(string(raw), "do-not-retain") {
		t.Fatal("secret in event detail")
	}
}
