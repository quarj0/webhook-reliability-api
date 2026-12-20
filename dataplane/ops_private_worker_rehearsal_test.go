package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type opsPermitTrace struct {
	before func()
	final  int
}

func (s *opsPermitTrace) TraceQueryStart(ctx context.Context, _ *pgx.Conn, q pgx.TraceQueryStartData) context.Context {
	if s.before != nil && strings.Contains(q.SQL, "INSERT INTO hookstride_data.destination_dispatch_limits") {
		before := s.before
		s.before = nil
		before()
	}
	if strings.Contains(q.SQL, "INSERT INTO hookstride_data.destination_permits") {
		s.final++
	}
	return ctx
}

func (s *opsPermitTrace) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

func TestOpsPrivateCommissionedWorkerFinalPermitRehearsal(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_OPS_PRIVATE_WORKER_FIXTURE_DSN")
	if dsn == "" {
		t.Skip("requires a fresh loopback versioned Ops upgrade fixture")
	}
	u, err := url.Parse(dsn)
	if err != nil || u.Scheme != "postgresql" || u.Hostname() != "127.0.0.1" ||
		u.Path != "/hookstride_ops_upgrade_fixture" || u.User == nil ||
		u.User.Username() != "ops_fixture" || u.Query().Get("sslmode") != "verify-full" {
		t.Fatal("only the exact disposable loopback owner fixture is allowed")
	}
	for key := range u.Query() {
		if key != "sslmode" && key != "sslrootcert" {
			t.Fatal("unexpected fixture connection option")
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	const target = "71000000-0000-0000-0000-000000000001"
	const workspace = "71000000-0000-0000-0000-000000000002"
	const allocation = "71000000-0000-0000-0000-000000000004"
	const handoff = "71000000-0000-0000-0000-000000000005"
	const enabled = "71000000-0000-0000-0000-000000000011"
	const sibling = "71000000-0000-0000-0000-000000000012"
	const disabled = "71000000-0000-0000-0000-000000000014"
	const fixtureURL = "https://worker-receiver.example.invalid/hook"
	owner, err := pgx.Connect(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer owner.Close(context.Background())
	runOwner := func(query string, args ...any) {
		t.Helper()
		if _, err := owner.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	var pristine bool
	if err := owner.QueryRow(ctx, "SELECT count(*)=0 FROM hookstride_data.ops_workspace_hold_receipts").Scan(&pristine); err != nil || !pristine {
		t.Fatal("expected fresh version-qualified fixture")
	}
	runOwner("INSERT INTO hookstride_data.destinations(project_id,id,active) VALUES ($1,$2,false)", enabled, disabled)
	runOwner(`INSERT INTO hookstride_data.events(id,project_id,destination_id,event_type,payload)
		VALUES ($2,$1,$2,'fixture.disabled','{}')`, enabled, disabled)
	runOwner(`INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination)
		VALUES ($2,$1,$2)`, enabled, disabled)

	// Exercise the existing production resolver with synthetic fixture config.
	key := make([]byte, 32)
	block, err := aes.NewCipher(key)
	if err != nil {
		t.Fatal(err)
	}
	aead, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		t.Fatal(err)
	}
	payload := []byte(`{"url":"` + fixtureURL + `","secret":"fixture-only"}`)
	for _, id := range []string{enabled, disabled} {
		envelope := aead.Seal(nil, nil, payload, []byte("hookstride:go-destination:v1:"+enabled+":"+id))
		runOwner(`INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at)
			VALUES ($1,$2,$3,clock_timestamp()+interval '10 minutes')`, enabled, id, envelope)
	}
	resolver, err := newProjectDeliveryResolver(enabled, key)
	if err != nil {
		t.Fatal(err)
	}

	publisherURL := *u
	publisherURL.User = url.User("ops_fixture_publisher")
	publisher, err := pgx.Connect(ctx, publisherURL.String())
	if err != nil {
		t.Fatal(err)
	}
	defer publisher.Close(context.Background())
	type queryRower interface {
		QueryRow(context.Context, string, ...any) pgx.Row
	}
	hold := func(db queryRower, expected int64, held bool) {
		t.Helper()
		var version int64
		err := db.QueryRow(ctx, `SELECT hold_version FROM hookstride_data.workspace_ops_hold_publish_v1(
			$1::uuid,$2::uuid,$3::text[]::uuid[],$4::uuid,7,1,$5::uuid,$6,$7,
			gen_random_uuid(),clock_timestamp()+interval '10 seconds')`,
			target, workspace, []string{enabled, sibling}, allocation, handoff, expected, held).Scan(&version)
		if err != nil || version != expected+1 {
			t.Fatalf("version-qualified fixture hold %v: version=%d, error=%v", held, version, err)
		}
	}
	assertState := func(pending, permits, attempts int, held bool, version int64) {
		t.Helper()
		var q, p, a int
		var stillDisabled, currentHold bool
		var currentVersion int64
		err := owner.QueryRow(ctx, `SELECT
			(SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1),
			(SELECT count(*) FROM hookstride_data.destination_permits WHERE project_id=$1),
			(SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id IN ($1,$2)),
			(SELECT NOT active FROM hookstride_data.destinations WHERE project_id=$1 AND id=$2),
			(SELECT held FROM hookstride_data.ops_workspace_hold_projection WHERE workspace_id=$3),
			(SELECT version FROM hookstride_data.ops_workspace_hold_projection WHERE workspace_id=$3)`,
			enabled, disabled, workspace).Scan(&q, &p, &a, &stillDisabled, &currentHold, &currentVersion)
		if err != nil || q != pending || p != permits || a != attempts ||
			!stillDisabled || currentHold != held || currentVersion != version {
			t.Fatalf("state q=%d permits=%d attempts=%d disabled=%v hold=%v version=%d err=%v",
				q, p, a, stillDisabled, currentHold, currentVersion, err)
		}
	}
	calls := 0
	newWorker := func(trace *opsPermitTrace) (deliveryWorker, *pgxpool.Pool) {
		t.Helper()
		workerURL := *u
		workerURL.User = url.User(productionWorkerLogin)
		cfg, err := pgxpool.ParseConfig(workerURL.String())
		if err != nil || cfg.ConnConfig.TLSConfig == nil {
			t.Fatal("could not verify Go worker fixture configuration")
		}
		host := net.ParseIP(cfg.ConnConfig.Host)
		if host == nil || !host.IsLoopback() || cfg.ConnConfig.TLSConfig.InsecureSkipVerify ||
			len(cfg.ConnConfig.Fallbacks) != 0 {
			t.Fatal("expected loopback-only worker with verified TLS and no fallback")
		}
		cfg.ConnConfig.RuntimeParams["hookstride.delivery_epoch"] = "1"
		cfg.ConnConfig.Tracer = trace
		pool, err := pgxpool.NewWithConfig(ctx, cfg)
		if err != nil {
			t.Fatal(err)
		}
		if err := checkProductionFleetBinding(ctx, pool, productionWorkerLogin, target); err != nil {
			t.Fatal(err)
		}
		store := postgresStore{pool}
		if !store.projectWorkerReady(ctx, []string{enabled}, false) || store.requireOpsHoldWorkerSchema(ctx) != nil {
			t.Fatal("commissioned worker failed actual schema or hold predicate readiness")
		}
		if err := store.checkDeliveryAuthority(ctx, []string{enabled}, false); err != nil {
			t.Fatal(err)
		}
		if enabled, err := deliveryOpsHoldRequired("1", true, false); err == nil || enabled {
			t.Fatal("requiring holds without final permits did not fail closed")
		}
		ops, err := deliveryOpsHoldRequired("1", true, true)
		if err != nil || !ops {
			t.Fatal("worker cannot use a hold fence without final permits")
		}
		return deliveryWorker{
			store: store, target: deliveryTarget{scope: destinationScope{project: enabled}},
			resolveTarget: resolver, commissioned: true, limitDestination: true, opsDestinationFence: ops,
			terminalNotices: true, client: &http.Client{Transport: probeTransport(func(r *http.Request) (*http.Response, error) {
				// No socket or public URL is contacted: this sentinel is
				// reached only by the real worker after the final permit.
				calls++
				if r.URL.String() != fixtureURL || r.Header.Get("X-Webhook-Id") != enabled ||
					r.Header.Get("X-Webhook-Destination") != enabled || r.Header.Get("X-Webhook-Signature") == "" {
					return nil, errors.New("disabled or unexpected fixture was dispatched")
				}
				assertState(2, 1, 0, false, 2)
				return &http.Response{StatusCode: http.StatusNoContent, Body: io.NopCloser(strings.NewReader(""))}, nil
			})},
		}, pool
	}

	trace := &opsPermitTrace{before: func() { hold(publisher, 0, true) }}
	worker, pool := newWorker(trace)
	discovered, err := worker.store.discoverDeliveryPage(ctx, "", fleetPageSize, true)
	if err != nil || !slices.Contains(discovered, enabled) {
		t.Fatalf("unexpected actual commissioned fleet page: %v / %v", discovered, err)
	}
	worked, err := worker.runOne(ctx)
	if err != nil || !worked || calls != 0 || trace.final != 1 || trace.before != nil {
		t.Fatalf("claim-to-hold-to-permit: worked=%v calls=%d final=%d err=%v", worked, calls, trace.final, err)
	}
	assertState(2, 0, 0, true, 1)
	pool.Close()

	// The tentative restore never commits. Reopening a worker and its
	// restricted DB pool must not undo the original durable fence.
	tx, err := publisher.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	hold(tx, 1, false)
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	restartTrace := &opsPermitTrace{}
	restarted, restartPool := newWorker(restartTrace)
	defer restartPool.Close()
	time.Sleep(250 * time.Millisecond)
	worked, err = restarted.runOne(ctx)
	if err != nil || worked || calls != 0 || restartTrace.final != 0 {
		t.Fatalf("restart under rolled-back restore: worked=%v calls=%d permits=%d err=%v",
			worked, calls, restartTrace.final, err)
	}
	assertState(2, 0, 0, true, 1)
	hold(publisher, 1, false)
	worked, err = restarted.runOne(ctx)
	if err != nil || !worked || calls != 1 || restartTrace.final != 1 {
		t.Fatalf("verified restore: worked=%v calls=%d permits=%d err=%v",
			worked, calls, restartTrace.final, err)
	}
	assertState(1, 0, 1, false, 2)
	worked, err = restarted.runOne(ctx)
	if err != nil || worked || calls != 1 {
		t.Fatalf("independently disabled destination should remain queued: worked=%v calls=%d err=%v", worked, calls, err)
	}
}
