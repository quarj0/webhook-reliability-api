package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestInboundMTLSExecuteOnlyPublisher(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	foreign := seedTenant(t, ctx, pool, 100)
	var workspace, otherWorkspace, generation string
	if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text,gen_random_uuid()::text,gen_random_uuid()::text").Scan(&workspace, &otherWorkspace, &generation); err != nil {
		t.Fatal(err)
	}
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	for _, fixture := range [][2]string{{tenant.project, workspace}, {foreign.project, otherWorkspace}} {
		exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", fixture[0], fixture[1])
		exec("UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=$1::uuid", fixture[0])
	}
	var external, internal, fingerprint [32]byte
	for _, b := range [][]byte{external[:], internal[:], fingerprint[:]} {
		if _, err := rand.Read(b); err != nil {
			t.Fatal(err)
		}
	}
	role := "mtls_publisher_" + hex.EncodeToString(external[:6])
	quoted := pgx.Identifier{role}.Sanitize()
	exec("CREATE ROLE " + quoted + " LOGIN PASSWORD 'mtls-fixture-local-only' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
	exec("INSERT INTO hookstride_data.mtls_runtime_authority(project_id,workspace_id,publisher_login,worker_login,listener_login,ingress_writer_login,inbound_enabled,outbound_enabled,expires_at) VALUES($1::uuid,$2::uuid,to_regrole($3)::oid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,to_regrole(session_user)::oid,true,false,now()+interval '30 minutes')", tenant.project, workspace, role)
	conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	conf.ConnConfig.User = role
	conf.ConnConfig.Password = "mtls-fixture-local-only"
	restricted, err := pgxpool.NewWithConfig(ctx, conf)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		restricted.Close()
		if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.mtls_runtime_authority WHERE project_id=$1::uuid", tenant.project); err != nil {
			t.Errorf("remove scope grant: %v", err)
		}
		if _, err := pool.Exec(ctx, "DROP OWNED BY "+quoted); err != nil {
			t.Errorf("drop privileges: %v", err)
		}
		if _, err := pool.Exec(ctx, "DROP ROLE "+quoted); err != nil {
			t.Errorf("drop role: %v", err)
		}
	})
	exec("GRANT USAGE ON SCHEMA hookstride_data TO " + quoted)
	publish := "SELECT hookstride_data.publish_inbound_mtls_binding($1::uuid,$2::uuid,$3,$4,$5,$6::uuid,$7)"
	revoke := "SELECT hookstride_data.revoke_missing_inbound_mtls_bindings($1::uuid,$2::uuid,$3::bytea[])"
	withRole := func(f func(pgx.Tx)) {
		t.Helper()
		tx, err := restricted.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer tx.Rollback(ctx)
		f(tx)
		if err := tx.Commit(ctx); err != nil && !errors.Is(err, pgx.ErrTxClosed) {
			t.Fatal(err)
		}
	}
	expiry := time.Now().Add(time.Minute)
	// No default privilege to the projection functions.
	withRole(func(tx pgx.Tx) {
		var accepted bool
		err := tx.QueryRow(ctx, publish, tenant.project, workspace, external[:], internal[:], fingerprint[:], generation, expiry).Scan(&accepted)
		var pgErr *pgconn.PgError
		if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
			t.Fatalf("ungranted publisher access: %v", err)
		}
		// Transaction aborted after expected permission denial.
		_ = tx.Rollback(ctx)
	})
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz) TO " + quoted)
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[]) TO " + quoted)
	check := func(project, ws string, digest [32]byte, until time.Time, want bool) {
		withRole(func(tx pgx.Tx) {
			var accepted bool
			if err := tx.QueryRow(ctx, publish, project, ws, external[:], digest[:], fingerprint[:], generation, until).Scan(&accepted); err != nil || accepted != want {
				t.Fatalf("publish result %v want %v: %v", accepted, want, err)
			}
		})
	}
	check(tenant.project, otherWorkspace, internal, expiry, false)
	check(foreign.project, workspace, internal, expiry, false)
	check(tenant.project, workspace, sha256.Sum256([]byte(tenant.key)), expiry, false)
	check(tenant.project, workspace, internal, time.Now().Add(6*time.Minute), false)
	check(foreign.project, otherWorkspace, internal, expiry, false)
	check(tenant.project, workspace, internal, expiry, true)
	store := postgresStore{pool}
	if _, err := store.boundMTLSLookup(ctx, fingerprint, external); err != nil {
		t.Fatalf("projected binding unavailable: %v", err)
	}
	check(foreign.project, otherWorkspace, internal, expiry, false)
	check(tenant.project, workspace, internal, expiry, true)
	now := time.Now()
	withRole(func(tx pgx.Tx) {
		var accepted bool
		if err := tx.QueryRow(ctx, revoke, foreign.project, workspace, [][]byte{}).Scan(&accepted); err != nil || accepted {
			t.Fatalf("foreign revocation accepted: %v %v", accepted, err)
		}
		if err := tx.QueryRow(ctx, revoke, tenant.project, workspace, [][]byte{}).Scan(&accepted); err != nil || !accepted {
			t.Fatalf("scoped revocation failed: %v %v", accepted, err)
		}
	})
	if _, err := store.boundMTLSLookup(ctx, fingerprint, external); !errors.Is(err, errAuthorization) {
		t.Fatalf("revoked binding accepted: %v", err)
	}
	check(tenant.project, workspace, internal, expiry, false)
	var revoked time.Time
	if err := pool.QueryRow(ctx, "SELECT revoked_at FROM hookstride_data.api_keys WHERE digest=$1", internal[:]).Scan(&revoked); err != nil || revoked.Before(now.Add(-time.Second)) {
		t.Fatalf("synthetic key not revoked: %v", err)
	}
	// Dedicated projector has no direct read of any binding.
	tx, err := restricted.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, "SET LOCAL ROLE "+quoted); err != nil {
		t.Fatal(err)
	}
	var count int
	err = tx.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.inbound_mtls_keys").Scan(&count)
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
		t.Fatalf("publisher direct credential read: %v", err)
	}
}
