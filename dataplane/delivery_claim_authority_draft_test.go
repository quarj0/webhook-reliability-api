package main

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	_ "embed"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

// This deliberately has no production/schema importer.
//go:embed delivery_claim_authority_draft.sql
var deliveryClaimAuthorityDraftSQL string

func claimFixtureRole(t *testing.T, ctx context.Context, admin *pgxpool.Pool, name string) *pgxpool.Pool {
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
	exec("GRANT SELECT ON hookstride_data.projects, hookstride_data.destinations, " +
		"hookstride_data.destination_delivery, hookstride_data.delivery_outbox, " +
		"hookstride_data.events TO " + role)
	exec("GRANT UPDATE (lease_token, available_at, payload_contract_snapshot) ON " +
		"hookstride_data.delivery_outbox TO " + role)
	exec("GRANT UPDATE (status) ON hookstride_data.events TO " + role)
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
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := admin.Exec(end, `
			DROP TRIGGER outbox_delivery_claim_login ON hookstride_data.delivery_outbox;
			DROP TRIGGER projects_delivery_authority_guard ON hookstride_data.projects;
			DROP FUNCTION hookstride_data.check_delivery_claim_login();
			DROP FUNCTION hookstride_data.check_delivery_authority_change();
			DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid, name, name);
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
	legacy := postgresStore{claimFixtureRole(t, ctx, admin, oldName)}
	compatible := postgresStore{claimFixtureRole(t, ctx, admin, newName)}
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
		for _, privilege := range []struct{ grant, revoke string }{
			{"UPDATE (delivery_authority_login) ON hookstride_data.projects", "UPDATE (delivery_authority_login) ON hookstride_data.projects"},
			{"INSERT (delivery_authority_login) ON hookstride_data.projects", "INSERT (delivery_authority_login) ON hookstride_data.projects"},
			{"TRUNCATE ON hookstride_data.delivery_outbox", "TRUNCATE ON hookstride_data.delivery_outbox"},
		} {
			exec("GRANT " + privilege.grant + " TO " + role)
			if _, err := admin.Exec(ctx, commission, tenant.project, newName, oldName); !claimAuthoritySQLState(err, "23514") {
				t.Fatalf("commissioning accepted unsafe privilege %s: %v", privilege.grant, err)
			}
			exec("REVOKE " + privilege.revoke + " FROM " + role)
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
	exec(`INSERT INTO hookstride_data.destination_delivery (project_id,destination_id,config,expires_at)
	VALUES ($1,$2,$3,now()+interval '5 minutes')`, scope.project, scope.destination, sealed)
	exec("UPDATE hookstride_data.projects SET config_expires_at=now()+interval '5 minutes' WHERE id=$1", scope.project)
	managed := destinationScope{project: tenant.project}

	if got, err := legacy.claimDelivery(ctx, managed, deliveryLease); got != nil || !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("legacy claim should fail before it gets the v2 job: %v", err)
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
	if got, err := compatible.claimDelivery(ctx, managed, deliveryLease); got == nil || err != nil || !got.reclaimed {
		t.Fatalf("compatible worker could not recover the expired lease: %v", err)
	}
	other := seedDelivery(t, ctx, postgresStore{admin}, spare)
	got, err := legacy.claimDelivery(ctx,
		destinationScope{project: spare.project, destination: spare.endpoints[0]}, deliveryLease)
	if err != nil || got == nil || got.id != other {
		t.Fatalf("uncommissioned project changed behavior: %v", err)
	}
}
