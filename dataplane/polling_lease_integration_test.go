package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestPollingLeasedConcurrentWorkers(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner, foreign := seedTenant(t, ctx, pool, 150), seedTenant(t, ctx, pool, 150)
	exec := func(stmt string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, stmt, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range []string{"polling_control_authority.sql", "polling_runtime_authority.sql", "polling_role_readiness.sql", "polling_lease_schema.sql", "polling_leases.sql", "polling_projection.sql"} {
		raw, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		exec(string(raw), pgx.QueryExecModeSimpleProtocol)
	}
	exec("ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only")
	t.Cleanup(func() {
		for _, stmt := range []string{
			"DELETE FROM hookstride_data.polling_group_leases WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1",
			"DELETE FROM hookstride_data.events WHERE project_id=$1 AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling')",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling'",
		} {
			if _, err := pool.Exec(ctx, stmt, owner.project); err != nil {
				t.Error(err)
			}
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK(transport='http')"); err != nil {
			t.Error(err)
		}
	})
	var dest, targetID string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.destinations(project_id,id,name,transport)
        VALUES($1,gen_random_uuid(),'lease fixture','polling') RETURNING id::text`, owner.project).Scan(&dest); err != nil {
		t.Fatal(err)
	}
	exec("UPDATE hookstride_data.projects SET polling_admission_epoch=gen_random_uuid(),polling_lease_epoch=gen_random_uuid(),config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=$1", owner.project)
	exec("SELECT hookstride_data.sync_polling_stream($1,$2,3)", owner.project, dest)
	store := postgresStore{pool}
	makeGroup := func(name string) string {
		result, err := store.createPollingConsumer(ctx, owner.project, dest, name)
		if err != nil {
			t.Fatal(err)
		}
		return result
	}
	firstGroup, otherGroup, boundedGroup := makeGroup("workers"), makeGroup("independent"), makeGroup("bounded")
	issue := func(consumer string, ack bool) issuedPollingCredential {
		grant, err := store.issuePollingCredential(ctx, issuePollingCredentialParams{ProjectID: owner.project, DestinationID: dest, ConsumerID: consumer, AllowRead: true, AllowAck: ack, ExpiresAt: time.Now().Add(time.Hour)})
		if err != nil {
			t.Fatal(err)
		}
		return grant
	}
	workerA, workerB, readOnly, independent, bounded := issue(firstGroup, true), issue(firstGroup, true), issue(firstGroup, false), issue(otherGroup, true), issue(boundedGroup, true)
	key := sha256.Sum256([]byte(owner.key))
	for i := 0; i < 110; i++ {
		if _, _, err := store.accept(ctx, key, acceptance{Deliveries: []delivery{{dest, "poll.lease.fixture", json.RawMessage(`{"fixture":true}`)}}}); err != nil {
			t.Fatal(err)
		}
	}
	role := "polling_lease_fixture_" + strings.ReplaceAll(owner.project, "-", "")[:16]
	roleSQL := pgx.Identifier{role}.Sanitize()
	exec("CREATE ROLE " + roleSQL + " LOGIN PASSWORD 'polling-lease-local-fixture' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if _, err := pool.Exec(end, "DELETE FROM hookstride_data.polling_runtime_receipts WHERE login_oid=to_regrole($1)::oid", role); err != nil {
			t.Error(err)
		}
		if _, err := pool.Exec(end, "DROP OWNED BY "+roleSQL+"; DROP ROLE "+roleSQL, pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Error(err)
		}
	})
	exec("GRANT USAGE ON SCHEMA hookstride_data TO " + roleSQL)
	for _, sig := range []string{"polling_lease_runtime_ready(uuid)", "poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)", "poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)"} {
		exec("GRANT EXECUTE ON FUNCTION hookstride_data." + sig + " TO " + roleSQL)
	}
	cfg, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig.User = role
	cfg.ConnConfig.Password = "polling-lease-local-fixture"
	runtime, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(runtime.Close)
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&targetID); err != nil {
		t.Fatal(err)
	}
	if !pollingLeaseRuntimeReady(ctx, runtime, targetID) || pollingRuntimeReady(ctx, runtime, targetID) || pollingLeaseRuntimeReady(ctx, pool, targetID) {
		t.Fatal("readiness did not fence old or privileged runtime")
	}
	if _, err := runtime.Exec(ctx, "SELECT * FROM hookstride_data.polling_group_leases"); err == nil {
		t.Fatal("runtime has direct lease reads")
	}
	var leased leasedPollingStore = pollingLeaseRuntimeStore{runtime}
	if cfg.ConnConfig.Host == "127.0.0.1" && cfg.ConnConfig.TLSConfig == nil {
		uri, err := url.Parse(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
		if err != nil {
			t.Fatal("invalid test URL")
		}
		uri.User = url.UserPassword(role, cfg.ConnConfig.Password)
		path := t.TempDir() + "/runtime.url"
		if err := os.WriteFile(path, []byte(uri.String()+"\n"), 0600); err != nil {
			t.Fatal(err)
		}
		managed := &managedPollingStore{target: targetID}
		runCtx, stop := context.WithCancel(ctx)
		done := make(chan struct{})
		go func() { defer close(done); managed.run(runCtx, path) }()
		t.Cleanup(func() { stop(); <-done })
		until := time.Now().Add(4 * time.Second)
		for !managed.ready(ctx) {
			if time.Now().After(until) {
				t.Fatal("runtime login was not discovered")
			}
			time.Sleep(10 * time.Millisecond)
		}
		leased = managed
	}
	scope := pollingTarget{owner.project, dest, firstGroup}
	type outcome struct {
		batch      []leasedPollingEvent
		credential issuedPollingCredential
		err        error
	}
	results := make(chan outcome, 2)
	for _, grant := range []issuedPollingCredential{workerA, workerB} {
		go func(g issuedPollingCredential) {
			batch, err := leased.claimPollingLease(ctx, g.Digest, scope, 5)
			results <- outcome{batch, g, err}
		}(grant)
	}
	a, b := <-results, <-results
	if a.err != nil || b.err != nil || len(a.batch) != 5 || len(b.batch) != 5 {
		t.Fatalf("concurrent claims: %+v %+v", a, b)
	}
	if a.batch[0].Position > b.batch[0].Position {
		a, b = b, a
	}
	if a.batch[0].Position != 1 || a.batch[4].Position != 5 || b.batch[0].Position != 6 || b.batch[4].Position != 10 || a.batch[0].LeaseID == b.batch[0].LeaseID {
		t.Fatalf("overlapping/disordered claims: %+v %+v", a.batch, b.batch)
	}
	reject := func(grant issuedPollingCredential, target pollingTarget, lease string, position int64, code string) {
		t.Helper()
		var pgErr *pgconn.PgError
		if _, err := leased.acknowledgePollingLease(ctx, grant.Digest, target, lease, position); !errors.As(err, &pgErr) || pgErr.Code != code {
			t.Fatalf("ack rejection got %v want %s", err, code)
		}
	}
	rejectRenewal := func(grant issuedPollingCredential, target pollingTarget, lease string, position int64, code string) {
		t.Helper()
		var pgErr *pgconn.PgError
		if _, err := leased.renewPollingLease(ctx, grant.Digest, target, lease, position); !errors.As(err, &pgErr) || pgErr.Code != code {
			t.Fatalf("renewal rejection got %v want %s", err, code)
		}
	}

	// Existing three-function roles still claim/ack but cannot renew until
	// granted precisely the new wrapper.
	rejectRenewal(a.credential, scope, a.batch[0].LeaseID, 1, "42501")
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint) TO " + roleSQL)
	if !pollingLeaseRuntimeReady(ctx, runtime, targetID) {
		t.Fatal("renewal grant disrupted existing claim/ack role readiness")
	}
	rejectRenewal(b.credential, scope, a.batch[0].LeaseID, 1, "HSP06")
	rejectRenewal(a.credential, pollingTarget{foreign.project, dest, firstGroup}, a.batch[0].LeaseID, 1, "HSP03")
	rejectRenewal(a.credential, pollingTarget{owner.project, dest, otherGroup}, a.batch[0].LeaseID, 1, "HSP03")
	rejectRenewal(readOnly, scope, a.batch[0].LeaseID, 1, "HSP03")
	// A lease already in flight on the old schema derives its immutable cap
	// from the previous deadline on its first renewal, not every heartbeat.
	var originalExpiry time.Time
	if err := pool.QueryRow(ctx, `UPDATE hookstride_data.polling_group_leases
	    SET expires_at=clock_timestamp()+interval '5 seconds',renew_until=NULL
	    WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND position=1 RETURNING expires_at`,
		owner.project, dest, firstGroup).Scan(&originalExpiry); err != nil {
		t.Fatal(err)
	}
	renewEnd, err := leased.renewPollingLease(ctx, a.credential.Digest, scope, a.batch[0].LeaseID, 1)
	if err != nil || time.Until(renewEnd) < 50*time.Second || time.Until(renewEnd) > 60*time.Second {
		t.Fatalf("renewal receipt did not extend the same live position: %v %v", renewEnd, err)
	}
	var fixedCap time.Time
	if _, err := leased.renewPollingLease(ctx, a.credential.Digest, scope, a.batch[0].LeaseID, 1); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, `SELECT renew_until FROM hookstride_data.polling_group_leases
	    WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND position=1`,
		owner.project, dest, firstGroup).Scan(&fixedCap); err != nil ||
		!fixedCap.Equal(originalExpiry.Add(4*time.Minute)) {
		t.Fatalf("mixed schema lease cap drifted: %v %v", fixedCap, err)
	}
	var neighbor time.Time
	if err := pool.QueryRow(ctx, `SELECT expires_at FROM hookstride_data.polling_group_leases
	    WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND position=2`,
		owner.project, dest, firstGroup).Scan(&neighbor); err != nil || !neighbor.Equal(a.batch[1].LeaseExpiresAt) {
		t.Fatalf("renewal unexpectedly changed sibling position: %v %v", neighbor, err)
	}
	// Same-group other credential, foreign project/group, unseen position,
	// read-only credential and stale lease all remain fenced.
	reject(b.credential, scope, a.batch[0].LeaseID, 1, "HSP06")
	reject(a.credential, pollingTarget{foreign.project, dest, firstGroup}, a.batch[0].LeaseID, 1, "HSP03")
	reject(a.credential, pollingTarget{owner.project, dest, otherGroup}, a.batch[0].LeaseID, 1, "HSP03")
	reject(a.credential, scope, a.batch[0].LeaseID, 6, "HSP06")
	reject(readOnly, scope, a.batch[0].LeaseID, 1, "HSP03")
	exec(`UPDATE hookstride_data.polling_group_leases SET expires_at=clock_timestamp()+interval '2 seconds'
	      WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND position=6`, owner.project, dest, firstGroup)
	if offset, err := leased.acknowledgePollingLease(ctx, b.credential.Digest, scope, b.batch[0].LeaseID, 6); err != nil || offset != 0 {
		t.Fatalf("out of order ack crossed a hole %d %v", offset, err)
	}
	rejectRenewal(b.credential, scope, b.batch[0].LeaseID, 6, "HSP06")
	exec("SELECT pg_sleep(2.05)")
	if offset, err := leased.acknowledgePollingLease(ctx, b.credential.Digest, scope, b.batch[0].LeaseID, 6); err != nil || offset != 0 {
		t.Fatalf("idempotent ack %d %v", offset, err)
	}

	detail, err := store.lookup(ctx, key, b.batch[0].ID)
	if err != nil || !strings.Contains(string(detail), `"acknowledged_groups": 1`) {
		t.Fatalf("history lost actual out-of-order ack: %s %v", detail, err)
	}
	for pos := int64(1); pos <= 5; pos++ {
		want := pos
		if pos == 5 {
			want = 6
		}
		if offset, err := leased.acknowledgePollingLease(ctx, a.credential.Digest, scope, a.batch[0].LeaseID, pos); err != nil || offset != want {
			t.Fatalf("contiguous ack %d want %d err %v", offset, want, err)
		}
	}
	// After expiry, another worker claims precisely the unacked hole. An old
	// lease ID can no longer acknowledge the reissued position.
	exec("UPDATE hookstride_data.polling_group_leases SET expires_at=clock_timestamp()-interval '1 second' WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND position IN (7,8,9,10)", owner.project, dest, firstGroup)
	reject(b.credential, scope, b.batch[0].LeaseID, 7, "HSP06")
	rejectRenewal(b.credential, scope, b.batch[0].LeaseID, 7, "HSP06")
	if offset, err := leased.acknowledgePollingLease(ctx, b.credential.Digest, scope, b.batch[0].LeaseID, 6); err != nil || offset != 6 {
		t.Fatalf("lost committed response after expiry should return contiguous offset: %d %v", offset, err)
	}
	reject(a.credential, scope, b.batch[0].LeaseID, 6, "HSP06")
	recovered, err := leased.claimPollingLease(ctx, a.credential.Digest, scope, 4)
	if err != nil || len(recovered) != 4 || recovered[0].Position != 7 || recovered[3].Position != 10 || recovered[0].LeaseID == b.batch[0].LeaseID {
		t.Fatalf("expired lease redelivery: %+v %v", recovered, err)
	}
	reject(b.credential, scope, b.batch[0].LeaseID, 7, "HSP06")
	exec("UPDATE hookstride_data.projects SET polling_lease_epoch=gen_random_uuid() WHERE id=$1", owner.project)
	reject(a.credential, scope, recovered[0].LeaseID, 7, "HSP06")
	rejectRenewal(a.credential, scope, recovered[0].LeaseID, 7, "HSP06")
	epochRedelivery, err := leased.claimPollingLease(ctx, b.credential.Digest, scope, 4)
	if err != nil || len(epochRedelivery) != 4 || epochRedelivery[0].Position != 7 {
		t.Fatalf("old epoch recovery %+v %v", epochRedelivery, err)
	}

	exec("UPDATE hookstride_data.polling_credentials SET revoked_at=clock_timestamp() WHERE digest=$1", b.credential.Digest[:])
	reject(b.credential, scope, epochRedelivery[0].LeaseID, 7, "HSP03")
	rejectRenewal(b.credential, scope, epochRedelivery[0].LeaseID, 7, "HSP03")
	revokedRedelivery, err := leased.claimPollingLease(ctx, a.credential.Digest, scope, 4)
	if err != nil || len(revokedRedelivery) != 4 || revokedRedelivery[0].Position != 7 ||
		revokedRedelivery[0].LeaseID == epochRedelivery[0].LeaseID {
		t.Fatalf("revoked credential delayed reclaim: %+v %v", revokedRedelivery, err)
	}

	independentScope := pollingTarget{owner.project, dest, otherGroup}
	independentBatch, err := leased.claimPollingLease(ctx, independent.Digest, independentScope, 1)
	if err != nil || len(independentBatch) != 1 || independentBatch[0].Position != 1 {
		t.Fatalf("independent group %+v %v", independentBatch, err)
	}
	boundedScope := pollingTarget{owner.project, dest, boundedGroup}
	// A credential may be shared by multiple workers. Its claims still own
	// distinct random lease IDs and disjoint positions.
	sameResults := make(chan outcome, 2)
	for i := 0; i < 2; i++ {
		go func() {
			batch, err := leased.claimPollingLease(ctx, bounded.Digest, boundedScope, 10)
			sameResults <- outcome{batch, bounded, err}
		}()
	}
	sameA, sameB := <-sameResults, <-sameResults
	if sameA.err != nil || sameB.err != nil || len(sameA.batch) != 10 || len(sameB.batch) != 10 {
		t.Fatal("shared credential concurrency failed")
	}
	if sameA.batch[0].Position > sameB.batch[0].Position {
		sameA, sameB = sameB, sameA
	}
	if sameA.batch[0].Position != 1 || sameB.batch[0].Position != 11 || sameA.batch[0].LeaseID == sameB.batch[0].LeaseID {
		t.Fatal("shared credential duplicate claim")
	}
	for _, stmt := range []string{
		"UPDATE hookstride_data.polling_items SET position=position+1000 WHERE project_id=$1 AND destination_id=$2 AND position=1",
		"UPDATE hookstride_data.polling_group_leases SET position=position+1000 WHERE project_id=$1 AND destination_id=$2 AND position=1",
		"UPDATE hookstride_data.polling_group_leases SET acknowledged_at=NULL WHERE project_id=$1 AND destination_id=$2 AND position=1 AND acknowledged_at IS NOT NULL",
	} {
		var pgErr *pgconn.PgError
		if _, err := pool.Exec(ctx, stmt, owner.project, dest); !errors.As(err, &pgErr) || pgErr.Code != "23514" {
			t.Fatalf("immutable polling position/ack did not reject: %v", err)
		}
	}
	for i := 0; i < 8; i++ {
		batch, err := leased.claimPollingLease(ctx, bounded.Digest, boundedScope, 10)
		if err != nil || len(batch) != 10 {
			t.Fatalf("bounded claim %d %+v %v", i, batch, err)
		}
	}
	if batch, err := leased.claimPollingLease(ctx, bounded.Digest, boundedScope, 10); err != nil || len(batch) != 0 {
		t.Fatalf("unbounded in-flight window: %+v %v", batch, err)
	}
	var usage int
	if err := pool.QueryRow(ctx, "SELECT accepted FROM hookstride_data.monthly_usage WHERE project_id=$1", owner.project).Scan(&usage); err != nil || usage != 110 {
		t.Fatalf("poll/ack charged intake: %d %v", usage, err)
	}

	// Actual mounted lease HTTP request/response, not the dormant cursor mux.
	handler := (api{publicV2API: true, pollingLease: &pollingLeaseEndpoint{store: leased, check: func(ctx context.Context) bool { return pollingLeaseRuntimeReady(ctx, runtime, targetID) }}}).routes()
	req := httptest.NewRequest(http.MethodGet, "/api/v2/health/", nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	if rec.Code != 200 || rec.Header().Get("X-Hookstride-Polling-Stream") != "whpc-lease-v1" {
		t.Fatal("lease capability missing")
	}
	post := func(action, body string, want int) string {
		t.Helper()
		req := httptest.NewRequest(http.MethodPost, "/api/v2/polling/"+owner.project+"/"+dest+"/"+otherGroup+"/"+action+"/", strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+independent.Token)
		req.Header.Set("Content-Type", "application/json")
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != want {
			t.Fatalf("%s status=%d body=%s want=%d", action, rec.Code, rec.Body.String(), want)
		}
		return rec.Body.String()
	}
	post("ack", `{"position":"1"}`, 400)
	post("renew", `{"position":"1"}`, 400)
	var cap time.Time
	if err := pool.QueryRow(ctx, `UPDATE hookstride_data.polling_group_leases
	    SET expires_at=clock_timestamp()+interval '4 seconds',renew_until=clock_timestamp()+interval '5 seconds'
	    WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND position=1 RETURNING renew_until`,
		owner.project, dest, otherGroup).Scan(&cap); err != nil {
		t.Fatal(err)
	}
	renewReq := `{"position":"1","lease_id":"` + independentBatch[0].LeaseID + `"}`
	for range 2 {
		body := post("renew", renewReq, 200)
		var receipt leasedPollingEvent
		if err := json.Unmarshal([]byte(body), &receipt); err != nil ||
			receipt.LeaseID != independentBatch[0].LeaseID || !receipt.LeaseExpiresAt.Equal(cap) {
			t.Fatalf("renewal shortened or exceeded the fixed cap: %s %v", body, err)
		}
	}
	body := post("poll", `{"limit":1}`, 200)
	if !strings.Contains(body, `"position":"2"`) || !strings.Contains(body, `"lease_id":`) || !strings.Contains(body, `"lease_expires_at":`) {
		t.Fatalf("lease wire metadata missing: %s", body)
	}
	post("ack", `{"position":"1","lease_id":"`+independentBatch[0].LeaseID+`"}`, 200)
	post("ack", `{"position":"2","lease_id":"`+independentBatch[0].LeaseID+`"}`, 409)
	reject(independent, independentScope, independentBatch[0].LeaseID, 2, "HSP06")
}
