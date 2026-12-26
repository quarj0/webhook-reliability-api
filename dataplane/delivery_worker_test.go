package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net"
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
	worker := deliveryWorker{target: deliveryTarget{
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
	// An older worker's explicit column insert still works after the additive
	// schema change. Historical rows must not acquire invented path or reuse.
	historical := seedDelivery(t, ctx, store, tenant)
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.delivery_attempts
		(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,receiver_response_us)
		VALUES($1::uuid,1,200,'delivered',10,1,1000)`, historical); err != nil {
		t.Fatal(err)
	}
	historicalRaw, err := store.lookup(ctx, sha256.Sum256([]byte(tenant.key)), historical)
	if err != nil {
		t.Fatal(err)
	}
	var historicalDetail struct {
		Attempts []map[string]any `json:"attempts"`
	}
	if err := json.Unmarshal(historicalRaw, &historicalDetail); err != nil || len(historicalDetail.Attempts) != 1 {
		t.Fatalf("old worker detail: %s %v", historicalRaw, err)
	}
	for _, field := range []string{"observed_network_path", "observed_tls_peer", "observed_connection_reused"} {
		if historicalDetail.Attempts[0][field] != nil {
			t.Fatalf("invented historical evidence: %s", field)
		}
	}
	// The existing mandatory PostgreSQL fixture must exercise both actual
	// proxy transports and reused connections, not just loopback HTTPS.
	t.Run("proxy-cold-warm", testDeliveryAttemptEvidenceProxyColdWarm)
}

func testDeliveryAttemptEvidenceProxyColdWarm(t *testing.T) {
	for _, encrypted := range []bool{false, true} {
		t.Run(map[bool]string{false: "http_proxy", true: "https_proxy"}[encrypted], func(t *testing.T) {
			deliveryAttemptEvidenceProxyColdWarm(t, encrypted)
		})
	}
}

func deliveryAttemptEvidenceProxyColdWarm(t *testing.T, encrypted bool) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 10)
	ids := []string{seedDelivery(t, ctx, store, tenant), seedDelivery(t, ctx, store, tenant)}
	var received atomic.Int64
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		id := r.Header.Get("X-Webhook-Id")
		if id != ids[0] && id != ids[1] {
			t.Error("unexpected fixture event")
		}
		verifyReceiverSignature(t, r, "fixture-only-secret", id, tenant.endpoints[0])
		received.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	var tunnels atomic.Int64
	proxyHandler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodConnect || r.Host != receiver.Listener.Addr().String() {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		upstream, err := net.DialTimeout("tcp", receiver.Listener.Addr().String(), time.Second)
		if err != nil {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		defer upstream.Close()
		conn, rw, err := w.(http.Hijacker).Hijack()
		if err != nil {
			return
		}
		defer conn.Close()
		tunnels.Add(1)
		_, _ = rw.WriteString("HTTP/1.1 200 Connection Established\r\n\r\n")
		_ = rw.Flush()
		done := make(chan struct{})
		go func() {
			_, _ = io.Copy(upstream, rw)
			_ = upstream.Close()
			close(done)
		}()
		_, _ = io.Copy(conn, upstream)
		_ = conn.Close()
		<-done
	})
	var proxyServer *httptest.Server
	if encrypted {
		proxyServer = httptest.NewTLSServer(proxyHandler)
	} else {
		proxyServer = httptest.NewServer(proxyHandler)
	}
	defer proxyServer.Close()
	proxy, err := url.Parse(proxyServer.URL)
	if err != nil {
		t.Fatal(err)
	}
	// DNS is client-to-proxy, while CONNECT hides receiver DNS/TCP.
	if !encrypted {
		proxy.Host = net.JoinHostPort("localhost", proxy.Port())
	}
	client := deliveryReceiverClient(proxy, 1)
	defer client.CloseIdleConnections()
	client.Transport.(*http.Transport).TLSClientConfig = receiver.Client().Transport.(*http.Transport).TLSClientConfig.Clone()
	worker := deliveryWorker{store: store, client: client, target: deliveryTarget{
		scope: destinationScope{tenant.project, tenant.endpoints[0]}, url: receiver.URL, secret: []byte("fixture-only-secret"),
	}}
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, true)
	if received.Load() != 2 || tunnels.Load() != 1 {
		t.Fatalf("expected 2 real requests via one tunnel; got %d/%d", received.Load(), tunnels.Load())
	}
	var cold, warm int
	for _, id := range ids {
		raw, err := store.lookup(ctx, sha256.Sum256([]byte(tenant.key)), id)
		if err != nil {
			t.Fatal(err)
		}
		var detail struct {
			Attempts []map[string]any `json:"attempts"`
		}
		if err := json.Unmarshal(raw, &detail); err != nil || len(detail.Attempts) != 1 {
			t.Fatalf("attempt detail: %s %v", raw, err)
		}
		a := detail.Attempts[0]
		if a["observed_network_path"] != "egress_proxy" || a["status_code"] != float64(204) {
			t.Fatalf("wrong observed proxy evidence: %+v", a)
		}
		switch a["observed_connection_reused"] {
		case false:
			cold++
			if (!encrypted && a["observed_dns_ms"] == nil) || (encrypted && a["observed_dns_ms"] != nil) ||
				a["observed_connect_ms"] == nil || a["observed_tls_ms"] == nil || a["observed_tls_peer"] != "receiver" {
				t.Fatalf("cold attempt missing real client proxy DNS/TCP or receiver TLS: %+v", a)
			}
		case true:
			warm++
			if a["observed_dns_ms"] != nil || a["observed_connect_ms"] != nil || a["observed_tls_ms"] != nil || a["observed_tls_peer"] != nil {
				t.Fatalf("warm attempt fabricated new phase: %+v", a)
			}
		default:
			t.Fatal("missing connection observation")
		}
	}
	if cold != 1 || warm != 1 {
		t.Fatalf("wrong cold/warm observations %d/%d", cold, warm)
	}
}
