package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func dispatchFixtureExec(t *testing.T, ctx context.Context, pool *pgxpool.Pool, query string, args ...any) {
	t.Helper()
	if _, err := pool.Exec(ctx, query, args...); err != nil {
		t.Fatal(err)
	}
}

func dispatchFixtureAuthority(t *testing.T, ctx context.Context, pool *pgxpool.Pool, tenant testTenant) string {
	t.Helper()
	// Isolate the minimum authority fixture if the broader bootstrap is not
	// already installed. Never leave fixture columns behind for other tests.
	var exists bool
	if err := pool.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM pg_attribute
		WHERE attrelid='hookstride_data.projects'::regclass AND attname='delivery_authority_handoff_epoch'
		AND NOT attisdropped)`).Scan(&exists); err != nil {
		t.Fatal(err)
	}
	if !exists {
		dispatchFixtureExec(t, ctx, pool, `ALTER TABLE hookstride_data.projects ADD COLUMN delivery_authority_handoff_epoch uuid,
			ADD COLUMN delivery_authority_login oid, ADD COLUMN delivery_authority_epoch bigint`)
		t.Cleanup(func() {
			dispatchFixtureExec(t, ctx, pool, `ALTER TABLE hookstride_data.projects
			DROP COLUMN delivery_authority_handoff_epoch,DROP COLUMN delivery_authority_login,DROP COLUMN delivery_authority_epoch`)
		})
	}
	var epoch string
	if err := pool.QueryRow(ctx, `UPDATE hookstride_data.projects
		SET delivery_authority_handoff_epoch=gen_random_uuid(),config_expires_at=clock_timestamp()+interval '5 minutes'
		WHERE id=$1::uuid RETURNING delivery_authority_handoff_epoch::text`, tenant.project).Scan(&epoch); err != nil {
		t.Fatal(err)
	}
	for _, dst := range tenant.endpoints {
		dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery(project_id,destination_id,config,expires_at)
			VALUES($1::uuid,$2::uuid,'\x01',clock_timestamp()+interval '5 minutes')`, tenant.project, dst)
	}
	return epoch
}

func managedClaim(t *testing.T, ctx context.Context, store postgresStore, tenant testTenant) *deliveryJob {
	t.Helper()
	job, err := store.claimWithDispatchPolicy(ctx, destinationScope{project: tenant.project}, deliveryLease, false, false, false, true)
	if err != nil {
		t.Fatal(err)
	}
	return job
}

func TestManagedDestinationRateRaceAndPolicyDebt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	first := seedTenant(t, ctx, pool, 20)
	second := seedTenant(t, ctx, pool, 20)
	for range 4 {
		seedDelivery(t, ctx, store, first)
	}
	isolated := seedDelivery(t, ctx, store, second)
	epoch := dispatchFixtureAuthority(t, ctx, pool, first)
	dispatchFixtureAuthority(t, ctx, pool, second)
	dispatchFixtureExec(t, ctx, pool, `INSERT INTO hookstride_data.destination_delivery_policies
		(project_id,destination_id,handoff_epoch,revision,mode,max_concurrency,requests,period_seconds,burst)
		VALUES($1::uuid,$2::uuid,$3::uuid,1,'fixed',4,2,60,2)`, first.project, first.endpoints[0], epoch)
	if _, err := store.claimDelivery(ctx, destinationScope{project: first.project}, deliveryLease); !claimAuthoritySQLState(err, "55000") {
		t.Fatalf("old worker did not fail closed: %v", err)
	}
	var jobs [3]*deliveryJob
	for i := range jobs {
		if jobs[i] = managedClaim(t, ctx, store, first); jobs[i] == nil {
			t.Fatal("fixture should claim before any permit is granted")
		}
	}
	var decisions [3]managedDispatch
	var errs [3]error
	var wg sync.WaitGroup
	for i, job := range jobs {
		wg.Go(func() { decisions[i], errs[i] = store.reserveManagedDispatch(ctx, first.project, *job) })
	}
	wg.Wait()
	granted, denied := 0, -1
	for i, d := range decisions {
		if errs[i] != nil {
			t.Fatal(errs[i])
		}
		if d.circuit != nil {
			granted++
			continue
		}
		if d.reason == "destination_rate" && d.delay > 20*time.Second {
			denied = i
		}
	}
	if granted != 2 || denied < 0 {
		t.Fatalf("burst oversubscribed or missing precise deferral: grants=%d decisions=%+v", granted, decisions)
	}
	// Fixed rate editing cannot erase accrued debt or an existing throttle.
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destination_delivery_policies
		SET requests=1,burst=1,revision=2 WHERE project_id=$1::uuid`, first.project)
	edit, err := store.reserveManagedDispatch(ctx, first.project, *jobs[denied])
	if err != nil || edit.circuit != nil || edit.reason != "destination_rate" || edit.delay < 80*time.Second {
		t.Fatalf("slower rate lost debt: %+v %v", edit, err)
	}
	var revision int64
	if err := pool.QueryRow(ctx, `SELECT policy_revision FROM hookstride_data.destination_dispatch_limits WHERE project_id=$1::uuid`, first.project).Scan(&revision); err != nil || revision != 2 {
		t.Fatalf("denial lost repriced state: %d %v", revision, err)
	}
	foreign := managedClaim(t, ctx, store, second)
	if foreign == nil || foreign.id != isolated {
		t.Fatal("rate-limited project blocked an unrelated project")
	}
	if d, err := store.reserveManagedDispatch(ctx, second.project, *jobs[denied]); err != nil || d.circuit != nil {
		t.Fatalf("foreign job received permission: %+v %v", d, err)
	}
	var attempts int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id
		WHERE e.project_id=$1::uuid`, first.project).Scan(&attempts); err != nil || attempts != 0 {
		t.Fatalf("reservation or denial fabricated attempts %d: %v", attempts, err)
	}
}

func TestManagedDestinationDefaultsCircuitAndSignedRetryAfter(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 20)
	for range 8 {
		seedDelivery(t, ctx, store, tenant)
	}
	dispatchFixtureAuthority(t, ctx, pool, tenant)
	var mu sync.Mutex
	calls, nextStatus := 0, 500
	secret := []byte("disposable-signed-receiver")
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		ts := r.Header.Get("X-Webhook-Timestamp")
		h := hmac.New(sha256.New, secret)
		h.Write([]byte(ts + "."))
		h.Write(body)
		signature := r.Header.Get("X-Webhook-Signature")
		if err != nil || ts == "" || r.Header.Get("X-Webhook-Destination") != tenant.endpoints[0] ||
			!strings.Contains(signature, hex.EncodeToString(h.Sum(nil))) {
			t.Error("receiver did not observe canonical signed bytes")
			w.WriteHeader(400)
			return
		}
		mu.Lock()
		defer mu.Unlock()
		calls++
		if nextStatus == 429 {
			w.Header().Set("Retry-After", "9")
		}
		w.WriteHeader(nextStatus)
	}))
	defer receiver.Close()
	worker := deliveryWorker{store: store, target: deliveryTarget{scope: destinationScope{project: tenant.project}},
		client: receiver.Client(), managedDispatchPolicy: true,
		resolveTarget: func(job deliveryJob) (deliveryTarget, error) {
			return deliveryTarget{scope: destinationScope{tenant.project, job.destination},
				url: receiver.URL, secret: secret}, nil
		}}
	for range circuitFailureThreshold {
		runClaim(t, ctx, worker, true)
	}
	runClaim(t, ctx, worker, false)
	if calls != circuitFailureThreshold {
		t.Fatalf("open circuit did not protect receiver: %d", calls)
	}
	dispatchFixtureExec(t, ctx, pool, `UPDATE hookstride_data.destination_circuits SET open_until=statement_timestamp()-interval '1 second'
		WHERE project_id=$1::uuid`, tenant.project)
	nextStatus = 204
	runClaim(t, ctx, worker, true)
	nextStatus = 429
	runClaim(t, ctx, worker, true)
	runClaim(t, ctx, worker, false)
	var retry float64
	if err := pool.QueryRow(ctx, `SELECT EXTRACT(epoch FROM (blocked_until-clock_timestamp()))::float
		FROM hookstride_data.destination_dispatch_limits WHERE project_id=$1::uuid`, tenant.project).Scan(&retry); err != nil || retry < 8 {
		t.Fatalf("receiver Retry-After not respected: %.3f %v", retry, err)
	}
	var notices, attempts int
	if err := pool.QueryRow(ctx, `SELECT
		(SELECT count(*) FROM hookstride_data.recovery_notices WHERE project_id=$1::uuid AND kind='delivery_recovered'),
		(SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id
		 WHERE e.project_id=$1::uuid)`, tenant.project).Scan(&notices, &attempts); err != nil || notices != 1 || attempts != 7 {
		t.Fatalf("unexpected signed attempt or recovery accounting: notices=%d attempts=%d err=%v", notices, attempts, err)
	}
}

func TestManagedDestinationRestrictedWorkerHalfOpen(t *testing.T) {
	ctx, admin := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, admin, 20)
	for range 3 {
		seedDelivery(t, ctx, postgresStore{admin}, tenant)
	}
	epoch := dispatchFixtureAuthority(t, ctx, admin, tenant)
	const role = "dispatch_policy_fixture_worker"
	const fixturePassword = "disposable-only-dispatch-worker-test"
	dispatchFixtureExec(t, ctx, admin, `CREATE ROLE dispatch_policy_fixture_worker LOGIN PASSWORD '`+fixturePassword+`'`)
	t.Cleanup(func() {
		closeCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		dispatchFixtureExec(t, closeCtx, admin, `DROP OWNED BY dispatch_policy_fixture_worker; DROP ROLE dispatch_policy_fixture_worker`)
	})
	dispatchFixtureExec(t, ctx, admin, `
		GRANT USAGE ON SCHEMA hookstride_data TO dispatch_policy_fixture_worker;
		GRANT EXECUTE ON FUNCTION hookstride_data.lock_destination_dispatch_authority(uuid) TO dispatch_policy_fixture_worker;
		GRANT SELECT ON hookstride_data.projects,hookstride_data.destinations,hookstride_data.events,
		       hookstride_data.delivery_outbox,hookstride_data.destination_delivery,
		       hookstride_data.destination_delivery_policies TO dispatch_policy_fixture_worker;
		GRANT UPDATE(lease_token,available_at) ON hookstride_data.delivery_outbox TO dispatch_policy_fixture_worker;
		GRANT UPDATE(status,terminal_reason,dispatch_block_reason) ON hookstride_data.events TO dispatch_policy_fixture_worker;
		GRANT SELECT,INSERT,UPDATE ON hookstride_data.destination_circuits,
		       hookstride_data.destination_dispatch_limits TO dispatch_policy_fixture_worker;
		GRANT SELECT,INSERT,DELETE ON hookstride_data.destination_permits TO dispatch_policy_fixture_worker`)
	dispatchFixtureExec(t, ctx, admin, `UPDATE hookstride_data.projects SET delivery_authority_login=to_regrole($2)::oid,
		delivery_authority_epoch=1 WHERE id=$1::uuid`, tenant.project, role)
	dispatchFixtureExec(t, ctx, admin, `INSERT INTO hookstride_data.destination_delivery_policies
		(project_id,destination_id,handoff_epoch,revision,mode,max_concurrency,requests,period_seconds,burst)
		VALUES($1::uuid,$2::uuid,$3::uuid,1,'fixed',3,2,60,2)`, tenant.project, tenant.endpoints[0], epoch)
	dispatchFixtureExec(t, ctx, admin, `INSERT INTO hookstride_data.destination_circuits
		(project_id,destination_id,generation,failures,open_until)
		VALUES($1::uuid,$2::uuid,5,5,clock_timestamp()-interval '1 second')`, tenant.project, tenant.endpoints[0])
	cfg, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig.User, cfg.ConnConfig.Password = role, fixturePassword
	cfg.ConnConfig.RuntimeParams["hookstride.delivery_epoch"] = "1"
	worker, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer worker.Close()
	if err := worker.Ping(ctx); err != nil {
		t.Fatalf("restricted test connection unavailable: %v", err)
	}
	store := postgresStore{worker}
	if !store.dispatchPolicyReady(ctx) || !store.retrySnapshotReady(ctx) {
		t.Fatal("restricted worker rejected compatible role/schema")
	}
	f := managedClaim(t, ctx, store, tenant)
	s := managedClaim(t, ctx, store, tenant)
	if f == nil || s == nil {
		t.Fatal("pre-probe lease not acquired")
	}
	var answers [2]managedDispatch
	var failed [2]error
	var wg sync.WaitGroup
	for i, job := range []*deliveryJob{f, s} {
		wg.Go(func() { answers[i], failed[i] = store.reserveManagedDispatch(ctx, tenant.project, *job) })
	}
	wg.Wait()
	if failed[0] != nil || failed[1] != nil {
		t.Fatalf("restricted reservation: %v", failed)
	}
	winners, blocked := 0, 0
	for _, a := range answers {
		if a.circuit != nil && a.circuit.probe != "" {
			winners++
		}
		if a.reason == "circuit_open" {
			blocked++
		}
	}
	if winners != 1 || blocked != 1 {
		t.Fatalf("half-open dispatch decision: %+v", answers)
	}
	var permits int
	if err := admin.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.destination_permits WHERE project_id=$1::uuid`,
		tenant.project).Scan(&permits); err != nil || permits != 1 {
		t.Fatalf("half-open denial spent a permit: %d %v", permits, err)
	}
	if _, err := worker.Exec(ctx, `UPDATE hookstride_data.destination_delivery_policies SET requests=100 WHERE project_id=$1::uuid`, tenant.project); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("worker can change desired caps: %v", err)
	}
}
