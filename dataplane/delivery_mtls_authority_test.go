package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestRequiredMTLSDeliveryAuthorityNoDowngrade(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	foreign := seedTenant(t, ctx, pool, 100)
	var workspace, foreignWorkspace, generation string
	if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text,gen_random_uuid()::text,gen_random_uuid()::text").Scan(&workspace, &foreignWorkspace, &generation); err != nil {
		t.Fatal(err)
	}
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, fixture := range [][2]string{{tenant.project, workspace}, {foreign.project, foreignWorkspace}} {
		exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", fixture[0], fixture[1])
		exec("INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at) VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,100,clock_timestamp()+interval '10 minutes')", fixture[1])
		exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=$1::uuid", fixture[0])
	}
	exec("INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,inbound_enabled,outbound_enabled,expires_at) VALUES($1::uuid,$2::uuid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,true,true,now()+interval '30 minutes')", tenant.project, workspace)
	destination := tenant.endpoints[0]
	blob := bytes.Repeat([]byte{9}, 64)
	publish := "SELECT hookstride_data.publish_mtls_delivery_projection($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5,$6,$7)"
	verify := "SELECT hookstride_data.verify_mtls_delivery_claim($1::uuid,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6::uuid,$7)"
	check := func(project, ws, dest string, expiry time.Time, want bool) {
		t.Helper()
		var ok bool
		if err := pool.QueryRow(ctx, publish, project, ws, dest, generation, blob, expiry, nil).Scan(&ok); err != nil || ok != want {
			t.Fatalf("publish=%v want=%v: %v", ok, want, err)
		}
	}
	expiry := time.Now().Add(2 * time.Minute)
	check(tenant.project, foreignWorkspace, destination, expiry, false)
	check(tenant.project, workspace, foreign.endpoints[0], expiry, false)
	check(tenant.project, workspace, destination, time.Now().Add(6*time.Minute), false)
	check(tenant.project, workspace, destination, expiry, true)
	// A legacy publisher with broad previous table grants cannot forge an
	// authorized projection by changing both the ciphertext and nonce.
	role := "mtls_legacy_" + strings.ReplaceAll(tenant.project, "-", "")[:16]
	quoted := pgx.Identifier{role}.Sanitize()
	exec("CREATE ROLE " + quoted + " LOGIN PASSWORD 'mtls-fixture-local-only' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
	exec("GRANT USAGE ON SCHEMA hookstride_data TO " + quoted)
	exec("GRANT SELECT,UPDATE ON hookstride_data.destination_delivery TO " + quoted)
	conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	conf.ConnConfig.User = role
	conf.ConnConfig.Password = "mtls-fixture-local-only"
	legacy, err := pgxpool.NewWithConfig(ctx, conf)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { legacy.Close(); exec("DROP OWNED BY " + quoted); exec("DROP ROLE " + quoted) })
	_, err = legacy.Exec(ctx, "UPDATE hookstride_data.destination_delivery SET config=convert_to('ordinary','UTF8'),mtls_projection_nonce=gen_random_uuid() WHERE project_id=$1 AND destination_id=$2", tenant.project, destination)
	var forged *pgconn.PgError
	if !errors.As(err, &forged) || forged.Code != "42501" {
		t.Fatalf("forged projection nonce accepted: %v", err)
	}
	// Even a role with EXECUTE cannot publish to an otherwise valid foreign
	// project/workspace pair unless separately commissioned for that project.
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea) TO " + quoted)
	var foreignAllowed bool
	if err := legacy.QueryRow(ctx, publish, foreign.project, foreignWorkspace, foreign.endpoints[0], generation, blob, expiry, nil).Scan(&foreignAllowed); err != nil || foreignAllowed {
		t.Fatalf("foreign project authority=%v: %v", foreignAllowed, err)
	}
	var pgErr *pgconn.PgError
	// Mixed-version ordinary publisher can neither overwrite ciphertext nor
	// clear the marker or remove its fence from an active destination.
	for _, q := range []string{
		"UPDATE hookstride_data.destination_delivery SET config=convert_to('ordinary','UTF8'),expires_at=now()+interval '1 minute' WHERE project_id=$1 AND destination_id=$2",
		"UPDATE hookstride_data.destination_delivery SET mtls_required=false WHERE project_id=$1 AND destination_id=$2",
		"DELETE FROM hookstride_data.destination_delivery WHERE project_id=$1 AND destination_id=$2",
	} {
		err := func() error { _, err := pool.Exec(ctx, q, tenant.project, destination); return err }()
		pgErr = nil
		if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
			t.Fatalf("downgrade accepted: %v", err)
		}
	}
	store := postgresStore{pool}
	key := sha256.Sum256([]byte(tenant.key))
	ev, _, err := store.accept(ctx, key, acceptance{Deliveries: []delivery{{destination, "mtls.fixture", json.RawMessage("{}")}}})
	if err != nil || len(ev) != 1 {
		t.Fatalf("fixture intake: %v", err)
	}
	job, err := store.claimDelivery(ctx, destinationScope{project: tenant.project}, deliveryLease)
	if err != nil || job == nil || job.id != ev[0].ID {
		t.Fatalf("fixture lease: %v", err)
	}
	digest := sha256.Sum256(blob)
	claim := func(ws, gen string, hash [32]byte, want bool) {
		t.Helper()
		var ok bool
		if err := pool.QueryRow(ctx, verify, tenant.project, ws, destination, gen, job.id, job.lease, hash[:]).Scan(&ok); err != nil || ok != want {
			t.Fatalf("claim=%v want=%v: %v", ok, want, err)
		}
	}
	claim(workspace, generation, digest, true)
	claim(foreignWorkspace, generation, digest, false)
	claim(workspace, foreign.project, digest, false)
	claim(workspace, generation, sha256.Sum256([]byte("wrong")), false)
	var ok bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.tombstone_required_mtls_delivery($1::uuid,$2::uuid,$3::uuid,$4::uuid)", tenant.project, workspace, destination, generation).Scan(&ok); err != nil || !ok {
		t.Fatalf("tombstone: %v %v", ok, err)
	}
	claim(workspace, generation, digest, false)
	err = func() error {
		_, err := pool.Exec(ctx, "UPDATE hookstride_data.destination_delivery SET config=convert_to('ordinary','UTF8'),expires_at=now()+interval '1 minute' WHERE project_id=$1 AND destination_id=$2", tenant.project, destination)
		return err
	}()
	if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
		t.Fatalf("tombstone downgrade: %v", err)
	}
	// An explicit full erasure still works after event cleanup and deactivation.
	exec("UPDATE hookstride_data.projects SET active=false WHERE id=$1", tenant.project)
	exec("DELETE FROM hookstride_data.delivery_outbox WHERE scope_project=$1", tenant.project)
	exec("DELETE FROM hookstride_data.events WHERE project_id=$1", tenant.project)
	exec("DELETE FROM hookstride_data.destination_delivery WHERE project_id=$1 AND destination_id=$2", tenant.project, destination)
}
