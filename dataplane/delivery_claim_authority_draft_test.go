package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// This deliberately has no production/schema importer.
//
//go:embed delivery_claim_authority_draft.sql
var deliveryClaimAuthorityDraftSQL string

//go:embed delivery_retention_authority.sql
var retentionSQL string

//go:embed delivery_fair_indexes.sql
var fairDeliveryFixtureIndexes string

func claimFixtureRole(t *testing.T, ctx context.Context, admin *pgxpool.Pool, name string, publisher bool) *pgxpool.Pool {
	t.Helper()
	role := pgx.Identifier{name}.Sanitize()
	// These login roles exist only in the disposable test database.
	const password = "disposable-worker-fixture"
	exec := func(q string) {
		t.Helper()
		if _, err := admin.Exec(ctx, q); err != nil {
			t.Fatal(err)
		}
	}
	exec("CREATE ROLE " + role + " LOGIN PASSWORD '" + password + "'")
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if _, err := admin.Exec(end, "DROP OWNED BY "+role+"; DROP ROLE "+role,
			pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Error(err)
		}
	})
	exec("GRANT USAGE ON SCHEMA hookstride_data TO " + role)
	if publisher {
		exec("GRANT INSERT, SELECT, UPDATE ON hookstride_data.destination_delivery TO " + role)
	} else {
		exec("GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid) TO " + role)
		exec("GRANT SELECT ON hookstride_data.projects, hookstride_data.destinations, " +
			"hookstride_data.destination_delivery, hookstride_data.delivery_outbox, " +
			"hookstride_data.events TO " + role)
		exec("GRANT UPDATE (lease_token, available_at, payload_contract_snapshot) ON " +
			"hookstride_data.delivery_outbox TO " + role)
		exec("GRANT DELETE, UPDATE (completed_attempts) ON hookstride_data.delivery_outbox TO " + role)
		exec("GRANT SELECT, INSERT, UPDATE ON hookstride_data.destination_circuits TO " + role)
		exec("GRANT SELECT, INSERT, UPDATE ON hookstride_data.destination_dispatch_limits TO " + role)
		exec("GRANT SELECT, INSERT, DELETE ON hookstride_data.destination_permits TO " + role)
		exec("GRANT INSERT(project_id,last_sequence), UPDATE(last_sequence), SELECT(last_sequence,project_id) ON hookstride_data.recovery_notice_sequences TO " + role)
		exec("GRANT INSERT(project_id,sequence,destination_id,generation,kind,event_id) ON hookstride_data.recovery_notices TO " + role)
		exec("GRANT INSERT ON hookstride_data.delivery_attempts TO " + role)
		exec("GRANT UPDATE (status) ON hookstride_data.events TO " + role)
	}
	conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	conf.ConnConfig.User, conf.ConnConfig.Password = name, password
	p, err := pgxpool.NewWithConfig(ctx, conf)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(p.Close)
	return p
}

func TestDeliveryWorkerEpoch(t *testing.T) {
	for _, tc := range []struct{ mode, epoch string }{
		{"1", ""}, {"1", "0"}, {"1", "-1"}, {"1", "01"}, {"1", "+1"},
		{"1", "9223372036854775808"}, {"0", "1"}, {"bad", ""},
	} {
		if _, err := deliveryWorkerEpoch(tc.mode, tc.epoch); err == nil {
			t.Fatalf("accepted invalid generation settings: %v", tc)
		}
	}
	for _, tc := range []struct{ mode, epoch string }{{"", ""}, {"0", ""}, {"1", "3"}} {
		if got, err := deliveryWorkerEpoch(tc.mode, tc.epoch); err != nil || got != tc.epoch {
			t.Fatalf("valid generation rejected: %v", tc)
		}
	}
}

func claimAuthoritySQLState(err error, expected string) bool {
	var pgerr *pgconn.PgError
	return errors.As(err, &pgerr) && pgerr.Code == expected
}

func TestDeliveryClaimAuthorityFencesLegacyWorkerBeforeV2(t *testing.T) {
	ctx, admin := deliveryTestDatabase(t)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := admin.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	exec(retentionSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := admin.Exec(end, `
			DROP FUNCTION hookstride_data.prune_commissioned_history(uuid);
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
			DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid, name, name, bigint);
			DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(uuid, name, name, uuid, uuid, bigint, uuid);
			DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(uuid, name, name, bigint, uuid, uuid, bigint, uuid);
			DROP TABLE hookstride_data.compatible_delivery_logins;
			ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope,
			    DROP COLUMN delivery_authority_allocation_id, DROP COLUMN delivery_authority_grant_epoch,
			    DROP COLUMN delivery_authority_handoff_epoch;
			ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_epoch, DROP COLUMN delivery_publisher_login;
			ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_login;`,
			pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Error(err)
		}
	})
	tenant := seedTenant(t, ctx, admin, 10)
	spare := seedTenant(t, ctx, admin, 10)
	suffix := strings.ReplaceAll(tenant.project, "-", "")
	oldName, newName := "claim_legacy_"+suffix, "claim_v2_"+suffix
	legacy := postgresStore{claimFixtureRole(t, ctx, admin, oldName, false)}
	workerAt := func(login *pgxpool.Pool, epoch string) postgresStore {
		t.Helper()
		pool := newRuntimePool(ctx, login.Config(), 2, epoch)
		t.Cleanup(pool.Close)
		return postgresStore{pool}
	}
	unpinned := claimFixtureRole(t, ctx, admin, newName, false)
	compatible := workerAt(unpinned, "1")
	rollbackName := "claim_previous_" + suffix
	previous := workerAt(claimFixtureRole(t, ctx, admin, rollbackName, false), "2")
	exec("INSERT INTO hookstride_data.compatible_delivery_logins SELECT oid FROM pg_roles WHERE rolname IN ($1, $2)", newName, rollbackName)
	publisherName := "config_" + suffix
	publisher := claimFixtureRole(t, ctx, admin, publisherName, true)
	exec("UPDATE hookstride_data.projects SET delivery_publisher_login=$1::regrole::oid WHERE id=$2", publisherName, tenant.project)
	id := seedDelivery(t, ctx, postgresStore{admin}, tenant)
	scope := destinationScope{project: tenant.project, destination: tenant.endpoints[0]}

	stale, err := admin.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = stale.Rollback(context.Background()) })
	var beforeClaim bool
	if err := stale.QueryRow(ctx, "SELECT lease_token IS NULL FROM hookstride_data.delivery_outbox WHERE event_id=$1",
		id).Scan(&beforeClaim); err != nil || !beforeClaim {
		t.Fatalf("could not capture the pre-claim snapshot: %v", err)
	}
	held, err := legacy.claimDelivery(ctx, scope, deliveryLease)
	if err != nil || held == nil || held.id != id {
		t.Fatalf("legacy must be able to claim before commissioning: %v", err)
	}
	commission := "SELECT hookstride_data.commission_delivery_claim_login($1::uuid, $2::name, $3::name)"
	if _, err := stale.Exec(ctx, commission, tenant.project, newName, oldName); !claimAuthoritySQLState(err, "25000") {
		t.Fatalf("commissioning accepted a stale REPEATABLE READ snapshot: %v", err)
	}
	if err := stale.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := admin.Exec(ctx, commission, tenant.project, newName, oldName); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("commissioning did not reject an undrained lease: %v", err)
	}
	// The synthetic job never contacted a receiver; release its test lease.
	exec("UPDATE hookstride_data.delivery_outbox SET lease_token=NULL, available_at=now() WHERE event_id=$1", id)
	oldRole := pgx.Identifier{oldName}.Sanitize()
	exec("GRANT UPDATE ON hookstride_data.projects TO " + oldRole)
	if _, err := admin.Exec(ctx, commission, tenant.project, newName, oldName); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("commissioning accepted a legacy role that could rewrite project state: %v", err)
	}
	exec("REVOKE UPDATE ON hookstride_data.projects FROM " + oldRole)
	// Table-level checks alone miss column-level project privileges. TRUNCATE
	// also bypasses row triggers, so neither worker may have that grant.
	for _, role := range []string{oldRole, pgx.Identifier{newName}.Sanitize()} {
		for _, privilege := range []string{
			"UPDATE (delivery_authority_login) ON hookstride_data.projects",
			"INSERT (delivery_authority_login) ON hookstride_data.projects",
			"DELETE ON hookstride_data.recovery_notices",
			"UPDATE (kind) ON hookstride_data.recovery_notices",
			"SELECT (event_id) ON hookstride_data.recovery_notices",
			"UPDATE (project_id) ON hookstride_data.recovery_notice_sequences",
			"TRUNCATE ON hookstride_data.destination_circuits",
			"TRUNCATE ON hookstride_data.destination_dispatch_limits",
			"TRUNCATE ON hookstride_data.destination_permits",
			"TRUNCATE ON hookstride_data.delivery_outbox",
			"INSERT (event_id) ON hookstride_data.delivery_outbox",
			"UPDATE (event_id) ON hookstride_data.delivery_outbox",
			"UPDATE (payload) ON hookstride_data.events",
			"DELETE ON hookstride_data.events",
			"UPDATE (outcome) ON hookstride_data.delivery_attempts",
			"DELETE ON hookstride_data.delivery_attempts",
			"UPDATE (config) ON hookstride_data.destination_delivery",
		} {
			exec("GRANT " + privilege + " TO " + role)
			if _, err := admin.Exec(ctx, commission, tenant.project, newName, oldName); !claimAuthoritySQLState(err, "23514") {
				t.Fatalf("commissioning accepted unsafe privilege %s: %v", privilege, err)
			}
			exec("REVOKE " + privilege + " FROM " + role)
		}
	}
	exec(commission, tenant.project, newName, oldName)
	if _, err := admin.Exec(ctx, commission, tenant.project, oldName, newName); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("commissioning unexpectedly replaced an existing authority: %v", err)
	}

	// Publish a real v2 ciphertext only after commissioning, using the same
	// scope binding and resolver that the production Go worker implements.
	key := make([]byte, 32)
	key[0] = 11
	block, err := aes.NewCipher(key)
	if err != nil {
		t.Fatal(err)
	}
	aead, err := cipher.NewGCMWithRandomNonce(block)
	if err != nil {
		t.Fatal(err)
	}
	config := []byte(`{"url":"https://example.com/test","secret":"synthetic",
		"payload_contract":{"payload_format":"raw","field_map":{}},"auth_mode":"signed","credential":""}`)
	aad := []byte("hookstride:go-destination:v2:" + tenant.project + ":" + scope.destination)
	sealed := aead.Seal(nil, nil, config, aad)
	if _, err := publisher.Exec(ctx, `INSERT INTO hookstride_data.destination_delivery (project_id,destination_id,config,expires_at)
	VALUES ($1,$2,$3,now()+interval '5 minutes')`, scope.project, scope.destination, sealed); err != nil {
		t.Fatalf("publisher could not install v2 config: %v", err)
	}
	exec("GRANT UPDATE (config) ON hookstride_data.destination_delivery TO " + oldRole)
	if _, err := legacy.db.Exec(ctx, "UPDATE hookstride_data.destination_delivery SET config=config WHERE project_id=$1", tenant.project); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("stale publisher was not fenced: %v", err)
	}
	exec("REVOKE UPDATE (config) ON hookstride_data.destination_delivery FROM " + oldRole)
	exec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '5 minutes' WHERE id=$1", scope.project)
	projects := []string{tenant.project}
	if legacy.requireDeliveryAuthority(ctx, projects) == nil ||
		compatible.requireDeliveryAuthority(ctx, []string{tenant.project, spare.project}) == nil {
		t.Fatal("startup admitted a stale or partially commissioned worker")
	}
	exec("ALTER TABLE hookstride_data.delivery_attempts DISABLE TRIGGER attempt_delivery_login")
	if compatible.requireDeliveryAuthority(ctx, projects) == nil {
		t.Fatal("startup accepted a disabled attempt guard")
	}
	exec("ALTER TABLE hookstride_data.delivery_attempts ENABLE TRIGGER attempt_delivery_login")
	if err := compatible.requireDeliveryAuthority(ctx, projects); err != nil {
		t.Fatal(err)
	}
	if !compatible.projectWorkerReady(ctx, projects, false) {
		t.Fatal("restricted worker rejected by project startup schema check")
	}
	if err := compatible.checkDeliveryAuthority(ctx, nil, true); err != nil {
		t.Fatalf("commissioned idle fleet was not admitted: %v", err)
	}
	if err := (postgresStore{unpinned}).checkDeliveryAuthority(ctx, nil, true); err == nil {
		t.Fatal("unpinned login admitted to idle fleet")
	}
	if got, err := compatible.discoverDeliveryPage(ctx, "", 10, true); err != nil || !slices.Equal(got, projects) {
		t.Fatalf("ready fleet did not select due work: %v, %v", got, err)
	}
	// A second independently commissioned project becomes discoverable without
	// changing a process environment variable. The unrelated spare stays out.
	extra := seedTenant(t, ctx, admin, 10)
	exec("UPDATE hookstride_data.projects SET delivery_publisher_login=$1::regrole::oid WHERE id=$2", publisherName, extra.project)
	exec(commission, extra.project, newName, oldName)
	exec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '5 minutes' WHERE id=$1", extra.project)
	wantFleet := []string{tenant.project, extra.project}
	slices.Sort(wantFleet)
	if got, err := compatible.discoverDeliveryPage(ctx, "", 10, true); err != nil || !slices.Equal(got, projects) {
		t.Fatalf("ready discovery included idle project: %v, %v", got, err)
	}
	firstPage, err := compatible.discoverCommissionedDeliveryProjects(ctx, "", 1)
	if err != nil || !slices.Equal(firstPage, wantFleet[:1]) {
		t.Fatalf("first fleet page: %v, %v", firstPage, err)
	}
	secondPage, err := compatible.discoverCommissionedDeliveryProjects(ctx, firstPage[0], 1)
	if err != nil || !slices.Equal(secondPage, wantFleet[1:]) {
		t.Fatalf("second fleet page: %v, %v", secondPage, err)
	}
	if got, err := compatible.discoverCommissionedDeliveryProjects(ctx, secondPage[0], 1); err != nil || len(got) != 0 {
		t.Fatalf("fleet page did not terminate: %v, %v", got, err)
	}
	for _, rejected := range []postgresStore{legacy, previous, {unpinned}} {
		if got, err := rejected.discoverCommissionedDeliveryProjects(ctx, "", 10); err != nil || len(got) != 0 {
			t.Fatalf("wrong login or epoch discovered tenant authority: %v, %v", got, err)
		}
	}
	exec("ALTER TABLE hookstride_data.delivery_attempts DISABLE TRIGGER attempt_delivery_login")
	if err := compatible.checkDeliveryAuthority(ctx, nil, true); err == nil {
		t.Fatal("idle fleet accepted a disabled claim guard")
	}
	if _, err := compatible.discoverCommissionedDeliveryProjects(ctx, "", 10); err == nil {
		t.Fatal("fleet discovery accepted a disabled claim guard")
	}
	exec("ALTER TABLE hookstride_data.delivery_attempts ENABLE TRIGGER attempt_delivery_login")
	exec("UPDATE hookstride_data.projects SET config_expires_at=now()-interval '1 second' WHERE id=$1", extra.project)
	if got, err := compatible.discoverCommissionedDeliveryProjects(ctx, "", 10); err != nil || !slices.Equal(got, projects) {
		t.Fatalf("expired authority was not excluded: %v, %v", got, err)
	}
	managed := destinationScope{project: tenant.project}

	if got, err := legacy.claimDelivery(ctx, managed, deliveryLease); got != nil || !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("legacy claim should fail before it gets the v2 job: %v", err)
	}
	for _, query := range []string{
		"UPDATE hookstride_data.delivery_outbox SET completed_attempts=99 WHERE event_id=$1",
		"DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1",
		"UPDATE hookstride_data.events SET status='failed' WHERE id=$1",
		"INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us) VALUES ($1,1,'failed',0,0)",
	} {
		if _, err := legacy.db.Exec(ctx, query, id); !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("legacy mutation was not fenced: %s: %v", query, err)
		}
	}
	var unleased bool
	if err := admin.QueryRow(ctx, "SELECT lease_token IS NULL FROM hookstride_data.delivery_outbox WHERE event_id=$1",
		id).Scan(&unleased); err != nil || !unleased {
		t.Fatalf("rejected legacy transaction changed the job lease: %v", err)
	}
	accepted, err := compatible.claimDelivery(ctx, managed, deliveryLease)
	if err != nil || accepted == nil || accepted.id != id {
		t.Fatalf("compatible worker did not claim the scoped job: %v", err)
	}
	resolve, err := newProjectDeliveryResolver(tenant.project, key)
	if err != nil {
		t.Fatal(err)
	}
	target, err := resolve(*accepted)
	if err != nil || target.payloadContract == nil || target.payloadContract.Format != "raw" {
		t.Fatalf("compatible worker could not resolve the versioned contract: %v", err)
	}
	frozen, err := compatible.freezeDeliveryContract(ctx, *accepted, target)
	if err != nil || frozen.Contract == nil || frozen.Contract.Format != "raw" {
		t.Fatalf("compatible worker could not pin the versioned contract: %v", err)
	}
	// Even with the fixture's ordinary UPDATE grants, the old login cannot
	// clear a compatible lease or change its due time without changing the token.
	for _, query := range []string{
		"UPDATE hookstride_data.delivery_outbox SET lease_token=NULL WHERE event_id=$1",
		"UPDATE hookstride_data.delivery_outbox SET available_at=now() WHERE event_id=$1",
		"UPDATE hookstride_data.delivery_outbox SET payload_contract_snapshot=payload_contract_snapshot WHERE event_id=$1",
	} {
		if _, err := legacy.db.Exec(ctx, query, id); !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("legacy login changed an owned lease: %v", err)
		}
	}
	var stillLeased bool
	if err := admin.QueryRow(ctx, "SELECT lease_token IS NOT NULL FROM hookstride_data.delivery_outbox WHERE event_id=$1", id).Scan(&stillLeased); err != nil || !stillLeased {
		t.Fatalf("rejected legacy updates removed the compatible lease: %v", err)
	}
	// Expiring the lease must not allow any version of the old login to reclaim it.
	makeDue(t, ctx, admin, id)
	if got, err := legacy.claimDelivery(ctx, managed, deliveryLease); got != nil || !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("legacy worker reclaimed the existing v2 job: %v", err)
	}
	recovered, err := compatible.claimDelivery(ctx, managed, deliveryLease)
	if recovered == nil || err != nil || !recovered.reclaimed {
		t.Fatalf("compatible worker could not recover the expired lease: %v", err)
	}
	transfer := "SELECT hookstride_data.commission_delivery_claim_login($1::uuid, $2::name, $3::name, $4::bigint)"
	if _, err := admin.Exec(ctx, transfer, tenant.project, rollbackName, newName, 1); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("transferred an active lease: %v", err)
	}
	result := deliveryResult{outcome: "delivered"}
	if ok, err := compatible.finishDelivery(ctx, *accepted, result); ok || err != nil {
		t.Fatalf("stale lease completion: ok=%v err=%v", ok, err)
	}
	if ok, err := legacy.finishDelivery(ctx, *recovered, result); ok || !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("legacy completion with current token: ok=%v err=%v", ok, err)
	}
	if ok, err := compatible.finishDelivery(ctx, *recovered, deliveryResult{outcome: "retry"}); !ok || err != nil {
		t.Fatalf("retry: ok=%v err=%v", ok, err)
	}
	if _, err := admin.Exec(ctx, transfer, tenant.project, oldName, newName, 1); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("transferred to an incompatible login: %v", err)
	}
	exec(transfer, tenant.project, rollbackName, newName, 1)
	if compatible.requireDeliveryAuthority(ctx, projects) == nil || previous.requireDeliveryAuthority(ctx, projects) != nil {
		t.Fatal("rollback did not transfer exclusive startup authority")
	}
	if got, err := compatible.discoverCommissionedDeliveryProjects(ctx, "", 10); err != nil || len(got) != 0 {
		t.Fatalf("displaced worker discovered authority: %v, %v", got, err)
	}
	if got, err := previous.discoverCommissionedDeliveryProjects(ctx, "", 10); err != nil || !slices.Equal(got, projects) {
		t.Fatalf("replacement worker did not discover authority: %v, %v", got, err)
	}
	if got, err := compatible.claimDelivery(ctx, managed, deliveryLease); got != nil || !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("displaced login claimed retry: %v", err)
	}
	next, err := previous.claimDelivery(ctx, managed, deliveryLease)
	if err != nil || next == nil || next.attempt != 2 {
		t.Fatalf("lost retry state: %v", err)
	}
	if ok, err := previous.acquireCoordinatedPermit(ctx, tenant.project, *next, false); !ok || err != nil {
		t.Fatalf("restricted fixed permit after rollback: ok=%v err=%v", ok, err)
	}
	result.destinationPermit = true
	if ok, err := previous.finishDelivery(ctx, *next, result); !ok || err != nil {
		t.Fatalf("finish: ok=%v err=%v", ok, err)
	}
	var complete bool
	if err := admin.QueryRow(ctx, `SELECT status='delivered'
		AND NOT EXISTS (SELECT FROM hookstride_data.delivery_outbox WHERE event_id=$1)
		AND (SELECT count(*) FROM hookstride_data.delivery_attempts WHERE event_id=$1)=2
		FROM hookstride_data.events WHERE id=$1`, id).Scan(&complete); err != nil || !complete {
		t.Fatalf("completion lost history or retained outbox row: %v", err)
	}
	exec(transfer, tenant.project, newName, rollbackName, 2)
	if _, err := admin.Exec(ctx, transfer, tenant.project, rollbackName, newName, 1); !claimAuthoritySQLState(err, "23514") {
		t.Fatalf("stale transfer succeeded after login rotation: %v", err)
	}
	// Run the actual claim, v2 dispatch, and completion path under the
	// restricted login. Route only to the local TLS fixture.
	if _, err := compatible.db.Exec(ctx, "SELECT event_id FROM hookstride_data.recovery_notices LIMIT 0"); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("worker unexpectedly has recovery notice access: %v", err)
	}
	signedID := seedDelivery(t, ctx, postgresStore{admin}, tenant)
	for _, staleWorker := range []postgresStore{compatible, {unpinned}} {
		staleWorker.db.Reset()
		if staleWorker.requireDeliveryAuthority(ctx, projects) == nil {
			t.Fatal("stale generation passed startup after login reuse")
		}
		if got, err := staleWorker.claimDelivery(ctx, managed, deliveryLease); got != nil || !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("stale generation claimed after login reuse: %v", err)
		}
		if _, _, err := pruneCommissionedHistory(ctx, staleWorker.db, tenant.project); !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("stale generation ran retention after login reuse: %v", err)
		}
	}
	compatible = workerAt(unpinned, "3")
	if err := compatible.requireDeliveryAuthority(ctx, projects); err != nil {
		t.Fatal(err)
	}
	var calls atomic.Int32
	receiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := calls.Add(1)
		if n > 1 && n <= circuitFailureThreshold+1 {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		raw, err := io.ReadAll(io.LimitReader(r.Body, 8192))
		mac := hmac.New(sha256.New, []byte("synthetic"))
		mac.Write([]byte(r.Header.Get("X-Webhook-Timestamp") + "."))
		mac.Write(raw)
		var payload struct{ Sequence int }
		if err != nil || json.Unmarshal(raw, &payload) != nil || payload.Sequence != 1 ||
			(n == 1 && r.Header.Get("X-Webhook-Id") != signedID) || r.Header.Get("X-Webhook-Destination") != scope.destination ||
			!hmac.Equal([]byte(r.Header.Get("X-Webhook-Signature")), []byte("v1="+hex.EncodeToString(mac.Sum(nil)))) {
			t.Error("invalid v2 payload, signature or scope")
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	transport := receiver.Client().Transport.(*http.Transport).Clone()
	defer transport.CloseIdleConnections()
	transport.DialContext = func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, receiver.Listener.Addr().String())
	}
	worker := deliveryWorker{store: compatible, circuit: true, limitDestination: true, adaptiveDestination: true, target: deliveryTarget{scope: managed},
		client: &http.Client{Transport: transport}, resolveTarget: resolve}
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, admin, signedID, 1, http.StatusNoContent, "delivered", "delivered")
	worker.adaptiveDestination = false
	worker.commissioned = true
	var retryID string
	for range circuitFailureThreshold {
		retryID = seedDelivery(t, ctx, postgresStore{admin}, tenant)
		runClaim(t, ctx, worker, true)
		checkAttempt(t, ctx, admin, retryID, 1, http.StatusServiceUnavailable, "retry", "pending")
		exec("UPDATE hookstride_data.delivery_outbox SET available_at=now()+interval '1 hour' WHERE event_id=$1", retryID)
	}
	makeDue(t, ctx, admin, retryID)
	runClaim(t, ctx, worker, false)
	exec("UPDATE hookstride_data.destination_circuits SET open_until=now()-interval '1 second' WHERE project_id=$1", tenant.project)
	runClaim(t, ctx, worker, true)
	checkAttempt(t, ctx, admin, retryID, 2, http.StatusNoContent, "delivered", "delivered")
	var notices string
	if err := admin.QueryRow(ctx, "SELECT string_agg(kind,',' ORDER BY sequence) FROM hookstride_data.recovery_notices WHERE project_id=$1", tenant.project).Scan(&notices); err != nil || notices != "circuit_opened,delivery_recovered" {
		t.Fatalf("unexpected circuit notices %q: %v", notices, err)
	}
	for _, query := range []string{
		"UPDATE hookstride_data.recovery_notice_sequences SET last_sequence=1 WHERE project_id=$1 AND $2::uuid IS NOT NULL",
		"INSERT INTO hookstride_data.recovery_notices(project_id,sequence,destination_id,generation,kind) VALUES ($1,3,$2,3,'circuit_opened')",
		"UPDATE hookstride_data.destination_circuits SET failures=1 WHERE project_id=$1 AND destination_id=$2",
		"UPDATE hookstride_data.destination_dispatch_limits SET concurrency=1 WHERE project_id=$1 AND destination_id=$2",
		"INSERT INTO hookstride_data.destination_permits(project_id,destination_id,lease_token,expires_at) VALUES ($1,$2,gen_random_uuid(),now())",
	} {
		if _, err := legacy.db.Exec(ctx, query, scope.project, scope.destination); !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("legacy worker could change dispatch coordination: %s: %v", query, err)
		}
	}
	other := seedDelivery(t, ctx, postgresStore{admin}, spare)
	for _, tc := range []struct {
		pool    *pgxpool.Pool
		project string
	}{{legacy.db, tenant.project}, {previous.db, tenant.project}, {compatible.db, spare.project}} {
		if _, _, err := pruneCommissionedHistory(ctx, tc.pool, tc.project); !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("unexpected retention authority: %v", err)
		}
	}
	input := acceptance{Key: "retention", Scope: scope.destination, WithDetail: true,
		Fingerprint: sha256.Sum256([]byte("retention")),
		Deliveries:  []delivery{{scope.destination, "booking.confirmed", json.RawMessage(`{}`)}}}
	digest := sha256.Sum256([]byte(tenant.key))
	store := postgresStore{admin}
	rows, _, err := store.accept(ctx, digest, input)
	if err != nil || len(rows) != 1 {
		t.Fatalf("receipt seed: %v", err)
	}
	expired := rows[0].ID
	exec("DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1", expired)
	exec("UPDATE hookstride_data.events SET status='failed' WHERE id=$1", expired)
	exec("UPDATE hookstride_data.events SET created_at=now()-interval '8 days' WHERE project_id IN ($1,$2)", tenant.project, spare.project)
	exec("UPDATE hookstride_data.delivery_attempts SET finished_at=now()-interval '8 days' WHERE event_id=$1", signedID)
	if n, _, err := pruneCommissionedHistory(ctx, compatible.db, tenant.project); err != nil || n != 2 {
		t.Fatalf("expected exactly two expired events, got %d: %v", n, err)
	}
	repeated, duplicate, err := store.accept(ctx, digest, input)
	if err != nil || !duplicate || len(repeated) != 1 || repeated[0].ID != expired {
		t.Fatalf("lost compact receipt: %v", err)
	}
	var pending int
	if err := admin.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1", tenant.project).Scan(&pending); err != nil || pending != circuitFailureThreshold-1 {
		t.Fatalf("retention changed pending retries: %d %v", pending, err)
	}
	got, err := legacy.claimDelivery(ctx,
		destinationScope{project: spare.project, destination: spare.endpoints[0]}, deliveryLease)
	if err != nil || got == nil || got.id != other {
		t.Fatalf("uncommissioned project changed behavior: %v", err)
	}

	// Start a fleet while this epoch has no due projects. Restore one
	// authorization, then commission another tenant while it is running.
	fleetStore := workerAt(unpinned, "1")
	var fleetCalls atomic.Int32
	fleetReceiver := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		destination := strings.TrimPrefix(r.URL.Path, "/")
		verifyReceiverSignature(t, r, "fleet-"+destination, r.Header.Get("X-Webhook-Id"), destination)
		fleetCalls.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	defer fleetReceiver.Close()
	fleetTransport := fleetReceiver.Client().Transport.(*http.Transport).Clone()
	defer fleetTransport.CloseIdleConnections()
	fleetTransport.DialContext = func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, fleetReceiver.Listener.Addr().String())
	}
	fleetCtx, cancelFleet := context.WithCancel(ctx)
	fleetDone := make(chan struct{})
	go func() {
		defer close(fleetDone)
		runCommissionedFleet(fleetCtx, deliveryWorker{
			store: fleetStore, commissioned: true, client: &http.Client{Transport: fleetTransport},
		}, key, 2)
	}()
	defer func() { cancelFleet(); <-fleetDone }()
	publishFleet := func(project testTenant) string {
		t.Helper()
		destination := project.endpoints[0]
		payload, err := json.Marshal(map[string]string{
			"url": "https://example.com/" + destination, "secret": "fleet-" + destination,
		})
		if err != nil {
			t.Fatal(err)
		}
		sealed := aead.Seal(nil, nil, payload, []byte("hookstride:go-destination:v1:"+project.project+":"+destination))
		if _, err := publisher.Exec(ctx, `
			INSERT INTO hookstride_data.destination_delivery (project_id,destination_id,config,expires_at)
			VALUES ($1,$2,$3,now()+interval '5 minutes')`, project.project, destination, sealed); err != nil {
			t.Fatal(err)
		}
		exec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '5 minutes' WHERE id=$1", project.project)
		return seedDelivery(t, ctx, store, project)
	}
	firstFleetID := publishFleet(extra)
	waitForStatus(t, ctx, admin, firstFleetID, "delivered")
	newTenant := seedTenant(t, ctx, admin, 10)
	exec("UPDATE hookstride_data.projects SET delivery_publisher_login=$1::regrole::oid WHERE id=$2", publisherName, newTenant.project)
	exec(commission, newTenant.project, newName, oldName)
	secondFleetID := publishFleet(newTenant)
	waitForStatus(t, ctx, admin, secondFleetID, "delivered")
	checkAttempt(t, ctx, admin, firstFleetID, 1, http.StatusNoContent, "delivered", "delivered")
	checkAttempt(t, ctx, admin, secondFleetID, 1, http.StatusNoContent, "delivered", "delivered")
	cancelFleet()
	<-fleetDone
	if fleetCalls.Load() != 2 {
		t.Fatalf("unexpected number of fleet receiver requests: %d", fleetCalls.Load())
	}

	t.Run("workspace_project_destination_fair_lanes", func(t *testing.T) {
		var targetID string
		if err := admin.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&targetID); err != nil {
			t.Fatal(err)
		}
		if fairFleetReady(ctx, fleetStore, targetID) {
			t.Fatal("old fleet role unexpectedly advertised the additive capability")
		}
		workerRole := pgx.Identifier{newName}.Sanitize()
		exec("GRANT EXECUTE ON FUNCTION hookstride_data.fair_delivery_scheduler_ready(uuid),hookstride_data.next_fair_delivery_scope(uuid,boolean) TO " + workerRole)
		if fairFleetReady(ctx, fleetStore, targetID) {
			t.Fatal("grant advertised a scheduler before the bounded lane indexes were ready")
		}
		exec(fairDeliveryFixtureIndexes, pgx.QueryExecModeSimpleProtocol)
		if !fairFleetReady(ctx, fleetStore, targetID) || fairFleetReady(ctx, fleetStore, "11111111-1111-4111-8111-111111111111") ||
			fairFleetReady(ctx, postgresStore{admin}, targetID) {
			t.Fatal("scheduler readiness did not enforce actual worker and pinned database")
		}
		if _, err := fleetStore.db.Exec(ctx, "SELECT * FROM hookstride_data.delivery_fair_fleet_cursor"); !claimAuthoritySQLState(err, "42501") {
			t.Fatalf("worker got direct scheduler state access: %v", err)
		}

		workspace := []string{
			"00000001-0000-4000-8000-000000000001",
			"00000001-0000-4000-8000-000000000002",
			"00000001-0000-4000-8000-000000000003",
		}
		group := make(map[string]int)
		var mixed destinationScope
		var foreignProject string
		for i, count := range []int{5, 1, 2} {
			for j := range count {
				project := seedTenant(t, ctx, admin, 50)
				if i == 0 && j == 0 {
					mixed = destinationScope{project.project, project.endpoints[0]}
				}
				events := store.accept
				for idx, destination := range project.endpoints {
					keyDigest := sha256.Sum256([]byte(project.key))
					for k := range 4 {
						accepted, _, err := events(ctx, keyDigest, acceptance{Deliveries: []delivery{
							{destination, "scheduler.fixture", json.RawMessage(`{}`)},
						}})
						if err != nil || len(accepted) != 1 {
							t.Fatalf("seed fair scope: %+v %v", accepted, err)
						}
						if i == 0 && j == 0 && idx == 0 && k == 0 {
							exec("UPDATE hookstride_data.delivery_outbox SET completed_attempts=1 WHERE event_id=$1", accepted[0].ID)
						}
					}
				}
				exec("UPDATE hookstride_data.projects SET delivery_publisher_login=$1::regrole::oid WHERE id=$2", publisherName, project.project)
				exec(commission, project.project, newName, oldName)
				exec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '5 minutes' WHERE id=$1", project.project)
				for _, destination := range project.endpoints {
					if _, err := publisher.Exec(ctx, `INSERT INTO hookstride_data.destination_delivery
						(project_id,destination_id,config,expires_at) VALUES ($1,$2,'fixture'::bytea,now()+interval '5 minutes')`, project.project, destination); err != nil {
						t.Fatal(err)
					}
				}
				exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)", project.project, workspace[i])
				group[project.project] = i
			}
		}
		foreignProject = spare.project
		exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,'00000001-0000-4000-8000-000000000004')", foreignProject)

		type offer struct {
			project, destination string
			recovery             bool
		}
		pick := func() offer {
			t.Helper()
			var chosen offer
			err := fleetStore.db.QueryRow(ctx, `SELECT project_id::text,destination_id::text,prefer_recovery
				FROM hookstride_data.next_fair_delivery_scope($1,true)`, targetID).
				Scan(&chosen.project, &chosen.destination, &chosen.recovery)
			if err != nil {
				t.Fatal(err)
			}
			return chosen
		}
		seen := make(map[string]map[string]int)
		lanes := []bool{}
		for i := range 120 {
			s := pick()
			owner, ok := group[s.project]
			if !ok || owner != i%3 {
				t.Fatalf("workspace rotation or authority failed on offer %d: %+v (workspace %d)", i, s, owner)
			}
			if seen[s.project] == nil {
				seen[s.project] = make(map[string]int)
			}
			seen[s.project][s.destination]++
			if s.project == mixed.project && s.destination == mixed.destination {
				lanes = append(lanes, s.recovery)
			}
		}
		if len(seen) != len(group) || len(lanes) != 4 || lanes[0] || lanes[1] || lanes[2] || !lanes[3] {
			t.Fatalf("rotation skipped a project or lane: %d/%d %v", len(seen), len(group), lanes)
		}
		// Simulate shared scheduling by competing worker connections. The
		// result order need not match goroutine completion order; the turns
		// must still divide evenly across workspaces.
		type concurrentOffer struct {
			project string
			err     error
		}
		concurrent := make(chan concurrentOffer, 18)
		for range 18 {
			go func() {
				var project string
				err := fleetStore.db.QueryRow(ctx, `SELECT project_id::text
				    FROM hookstride_data.next_fair_delivery_scope($1,true)`, targetID).Scan(&project)
				concurrent <- concurrentOffer{project, err}
			}()
		}
		turns := [3]int{}
		for range 18 {
			got := <-concurrent
			owner, ok := group[got.project]
			if !ok || got.err != nil {
				t.Fatalf("concurrent offer lost its exact scope: %+v", got)
			}
			turns[owner]++
		}
		if turns != [3]int{6, 6, 6} {
			t.Fatalf("concurrent workspaces received uneven offers: %v", turns)
		}
		for project, destinations := range seen {
			if len(destinations) != 2 {
				t.Fatalf("ready destination starved in project %s: %+v", project, destinations)
			}
		}
		// A different destination has only fresh work: offer recovery and
		// verify it borrows fresh without touching the mixed queue.
		var freshOnly destinationScope
		for destination := range seen[mixed.project] {
			if destination != mixed.destination {
				freshOnly = destinationScope{mixed.project, destination}
			}
		}
		job, err := fleetStore.claimFairDelivery(ctx, freshOnly, deliveryLease, false, false, false, true)
		if err != nil || job == nil || job.attempt != 1 || job.destination != freshOnly.destination {
			t.Fatalf("idle recovery did not borrow fresh on the exact scope: %+v %v", job, err)
		}
		exec("UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1 AND id=$2", freshOnly.project, freshOnly.destination)
		for range 20 {
			s := pick()
			if s.project == freshOnly.project && s.destination == freshOnly.destination {
				t.Fatalf("paused destination was offered: %+v", s)
			}
		}
		var usageBefore int
		if err := admin.QueryRow(ctx, "SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1", mixed.project).Scan(&usageBefore); err != nil {
			t.Fatal(err)
		}
		for i, expectedAttempt := range []int{1, 1, 1, 2} {
			job, err := fleetStore.claimFairDelivery(ctx, mixed, deliveryLease, false, false, false, false)
			if err != nil || job == nil {
				t.Fatalf("preferred class could not claim or borrow: %v", err)
			}
			// Three fresh deliveries, then borrow the already attempted fourth.
			if job.destination != mixed.destination || job.attempt != expectedAttempt {
				t.Fatalf("invalid fenced lane receipt at %d: %+v", i, job)
			}
			if wrote, err := fleetStore.finishDelivery(ctx, *job, deliveryResult{outcome: "delivered", commissioned: true}); !wrote || err != nil {
				t.Fatalf("chosen scoped delivery did not acknowledge: %v %v", wrote, err)
			}
		}
		var usageAfter int
		if err := admin.QueryRow(ctx, "SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1", mixed.project).Scan(&usageAfter); err != nil || usageAfter != usageBefore {
			t.Fatalf("fair scheduling changed accepted quota: %d→%d %v", usageBefore, usageAfter, err)
		}

		// Old commissioned projects may have valid due deliveries before intake
		// mapping is commissioned. Keep those leases serviceable even while
		// mapped work remains busy; do not invent a workspace or accept foreign
		// projects as compatibility candidates.
		unmapped := seedTenant(t, ctx, admin, 10)
		exec("UPDATE hookstride_data.projects SET delivery_publisher_login=$1::regrole::oid WHERE id=$2", publisherName, unmapped.project)
		exec(commission, unmapped.project, newName, oldName)
		dueID := publishFleet(unmapped)
		exec("DELETE FROM hookstride_data.workspace_intake_projects WHERE project_id=$1", foreignProject)
		if !fairFleetReady(ctx, fleetStore, targetID) {
			t.Fatal("unmapped delivery-authorized project disabled fair scheduler")
		}
		unmappedOffers := 0
		mappedOffers := 0
		for range 12 {
			s := pick()
			if s.project == unmapped.project {
				if s.destination != unmapped.endpoints[0] {
					t.Fatalf("unmapped project offered wrong scope: %+v", s)
				}
				unmappedOffers++
			} else if _, ok := group[s.project]; ok {
				mappedOffers++
			} else {
				t.Fatalf("unexpected or foreign project in compatibility lane: %+v", s)
			}
		}
		if unmappedOffers != 6 || mappedOffers != 6 {
			t.Fatalf("mixed mapped/unmapped work starved: %d/%d", mappedOffers, unmappedOffers)
		}
		job, err := fleetStore.claimFairDelivery(ctx, destinationScope{unmapped.project, unmapped.endpoints[0]}, deliveryLease, false, false, false, false)
		if err != nil || job == nil || job.id != dueID {
			t.Fatalf("unmapped authorized offer could not claim exact event: %+v %v", job, err)
		}
		if wrote, err := fleetStore.finishDelivery(ctx, *job, deliveryResult{outcome: "delivered", commissioned: true}); !wrote || err != nil {
			t.Fatalf("unmapped delivery did not acknowledge: %v %v", wrote, err)
		}
		// A subsequent mapping must take effect without restarting this worker.
		exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)", unmapped.project, workspace[1])
		_ = seedDelivery(t, ctx, store, unmapped)
		group[unmapped.project] = 1
		observed := false
		for range 30 {
			s := pick()
			if _, ok := group[s.project]; !ok {
				t.Fatalf("unexpected project after mapping transition: %+v", s)
			}
			observed = observed || s.project == unmapped.project
		}
		if !observed {
			t.Fatal("project did not join workspace rotation after mapping")
		}
	})
}

func TestPaidClaimAuthorityBindsInactivePreparedGrant(t *testing.T) {
	ctx, admin := deliveryTestDatabase(t)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := admin.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	// The base schema now owns managed_inbound_authority, including its
	// prepared_allocation_id column. Only the dormant publisher's project
	// columns are still draft-only. Use the real authority table in this test.
	exec(`
		ALTER TABLE hookstride_data.projects
		    ADD COLUMN paid_pending_allocation_id uuid,
		    ADD COLUMN paid_pending_allocation_epoch bigint;`, pgx.QueryExecModeSimpleProtocol)
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	exec(retentionSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := admin.Exec(end, `
			DROP FUNCTION hookstride_data.prune_commissioned_history(uuid);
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
			DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid, name, name, bigint);
			DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(uuid, name, name, uuid, uuid, bigint, uuid);
			DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(uuid, name, name, bigint, uuid, uuid, bigint, uuid);
			DROP TABLE hookstride_data.compatible_delivery_logins;
			ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope,
			    DROP COLUMN delivery_authority_allocation_id, DROP COLUMN delivery_authority_grant_epoch,
			    DROP COLUMN delivery_authority_handoff_epoch;
			ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_epoch, DROP COLUMN delivery_publisher_login;
			ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_login;
			ALTER TABLE hookstride_data.projects DROP COLUMN paid_pending_allocation_id,
			    DROP COLUMN paid_pending_allocation_epoch;`, pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Error(err)
		}
	})
	tenant := seedTenant(t, ctx, admin, 10)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if _, err := admin.Exec(end, `DELETE FROM hookstride_data.managed_inbound_authority
			WHERE project_id=$1::uuid`, tenant.project); err != nil {
			t.Error(err)
		}
	})
	sibling := seedTenant(t, ctx, admin, 10)
	event := seedDelivery(t, ctx, postgresStore{admin}, tenant)
	suffix := strings.ReplaceAll(tenant.project, "-", "")
	oldName, newName := "paid_legacy_"+suffix, "paid_v2_"+suffix
	legacy := claimFixtureRole(t, ctx, admin, oldName, false)
	login := claimFixtureRole(t, ctx, admin, newName, false)
	compatible := newRuntimePool(ctx, login.Config(), 2, "1")
	t.Cleanup(compatible.Close)
	publisherName := "paid_config_" + suffix
	claimFixtureRole(t, ctx, admin, publisherName, true)
	exec("UPDATE hookstride_data.projects SET delivery_publisher_login=$1::regrole::oid WHERE id=$2", publisherName, tenant.project)
	exec("INSERT INTO hookstride_data.compatible_delivery_logins VALUES ($1::regrole::oid)", newName)
	var workspace, allocation, handoff string
	var expiry time.Time
	if err := admin.QueryRow(ctx, `SELECT gen_random_uuid()::text, gen_random_uuid()::text,
	    gen_random_uuid()::text, clock_timestamp() + interval '5 minutes'`).Scan(
		&workspace, &allocation, &handoff, &expiry,
	); err != nil {
		t.Fatal(err)
	}
	exec(`UPDATE hookstride_data.projects SET active=false, monthly_limit=0,
	    config_expires_at=$2, paid_pending_allocation_id=$3, paid_pending_allocation_epoch=7
	    WHERE id=$1`, tenant.project, expiry, allocation)
	exec(`INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
	    VALUES ($1,$2)`, tenant.project, workspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grants
	    (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
	    VALUES ($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,10,$2,$3,7)`,
		workspace, expiry, allocation)
	exec(`INSERT INTO hookstride_data.workspace_intake_grant_projects (allocation_id,project_id)
	    VALUES ($1,$2)`, allocation, tenant.project)
	exec(`INSERT INTO hookstride_data.managed_inbound_authority
	    (project_id,prepared_allocation_id,expires_at) VALUES ($1,$2,$3)`,
		tenant.project, allocation, expiry)

	reject := func(project, scope, grant string, epoch int, barrier string) {
		t.Helper()
		_, err := admin.Exec(ctx, `SELECT hookstride_data.prepare_paid_delivery_claim_login(
		    $1::uuid,$2::name,$3::name,$4::uuid,$5::uuid,$6::bigint,$7::uuid)`,
			project, newName, oldName, scope, grant, epoch, barrier)
		if !claimAuthoritySQLState(err, "23514") {
			t.Fatalf("worker authority accepted invalid scope or state: %v", err)
		}
	}
	reject(tenant.project, sibling.project, allocation, 7, handoff)
	reject(tenant.project, workspace, sibling.project, 7, handoff)
	reject(tenant.project, workspace, allocation, 8, handoff)
	reject(sibling.project, workspace, allocation, 7, handoff)
	exec("UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp() WHERE allocation_id=$1", allocation)
	reject(tenant.project, workspace, allocation, 7, handoff)
	exec("UPDATE hookstride_data.workspace_intake_grants SET sealed_at=NULL WHERE allocation_id=$1", allocation)
	exec(`SELECT hookstride_data.prepare_paid_delivery_claim_login(
	    $1::uuid,$2::name,$3::name,$4::uuid,$5::uuid,7,$6::uuid)`,
		tenant.project, newName, oldName, workspace, allocation, handoff)
	reject(tenant.project, workspace, allocation, 7, handoff)

	var stillInactive bool
	var persisted, boundLogin string
	if err := admin.QueryRow(ctx, `SELECT NOT active, delivery_authority_handoff_epoch::text,
	    pg_catalog.pg_get_userbyid(delivery_authority_login)
	    FROM hookstride_data.projects WHERE id=$1`, tenant.project).Scan(
		&stillInactive, &persisted, &boundLogin,
	); err != nil || !stillInactive || persisted != handoff || boundLogin != newName {
		t.Fatalf("consumer proof changed admission or lost its handoff scope: %v", err)
	}
	if _, _, err := pruneCommissionedHistory(ctx, compatible, tenant.project); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("dormant worker could perform retention: %v", err)
	}
	const lease = "UPDATE hookstride_data.delivery_outbox SET lease_token=gen_random_uuid() WHERE event_id=$1"
	if _, err := legacy.Exec(ctx, lease, event); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("inactive project was not fenced from the old login: %v", err)
	}
	if _, err := compatible.Exec(ctx, lease, event); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("dormant authority opened a claim even for the future worker: %v", err)
	}
}
