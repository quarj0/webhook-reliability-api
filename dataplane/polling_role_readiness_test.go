package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestPollingRoleReadinessDistinctGrants(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	for _, file := range []string{"polling_control_authority.sql", "polling_runtime_authority.sql", "polling_role_readiness.sql", "polling_projection.sql"} {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(ctx, string(raw), pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Fatal(err)
		}
	}
	var targetID string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&targetID); err != nil {
		t.Fatal(err)
	}
	tenant := seedTenant(t, ctx, pool, 1)
	suffix := strings.ReplaceAll(tenant.project, "-", "")[:16]
	create := func(kind string, functions []string) (*pgxpool.Pool, string) {
		t.Helper()
		role := "polling_ready_" + kind + "_" + suffix
		quoted := pgx.Identifier{role}.Sanitize()
		if _, err := pool.Exec(ctx, "CREATE ROLE "+quoted+" LOGIN PASSWORD 'polling-role-readiness-local-fixture' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			clean, cancel := context.WithTimeout(context.Background(), time.Second)
			defer cancel()
			if _, err := pool.Exec(clean, "DROP OWNED BY "+quoted+"; DROP ROLE "+quoted, pgx.QueryExecModeSimpleProtocol); err != nil {
				t.Errorf("role cleanup: %v", err)
			}
		})
		if _, err := pool.Exec(ctx, "GRANT USAGE ON SCHEMA hookstride_data TO "+quoted); err != nil {
			t.Fatal(err)
		}
		for _, function := range functions {
			if _, err := pool.Exec(ctx, "GRANT EXECUTE ON FUNCTION hookstride_data."+function+" TO "+quoted); err != nil {
				t.Fatal(err)
			}
		}
		cfg, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
		if err != nil {
			t.Fatal(err)
		}
		cfg.ConnConfig.User = role
		cfg.ConnConfig.Password = "polling-role-readiness-local-fixture"
		connection, err := pgxpool.NewWithConfig(ctx, cfg)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(connection.Close)
		return connection, quoted
	}
	runtime, runtimeRole := create("runtime", []string{
		"polling_runtime_ready(uuid)", "poll_runtime_batch(bytea,uuid,uuid,uuid,integer,integer)",
		"poll_runtime_ack(bytea,uuid,uuid,uuid,bigint)",
	})
	control, controlRole := create("control", []string{
		"polling_control_ready(uuid)", "polling_project_capability(uuid,uuid,uuid,uuid)", "polling_control_inventory(uuid,uuid)",
		"polling_control_create_group(uuid,uuid,text,integer)",
		"polling_control_delete_group(uuid,uuid,uuid,text)",
		"polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
		"polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
		"polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)",
		"polling_control_revoke(uuid,uuid,uuid,uuid)",
	})
	controlReady := func(db *pgxpool.Pool) bool {
		var ready bool
		return db.QueryRow(ctx, "SELECT hookstride_data.polling_control_ready($1::uuid)", targetID).Scan(&ready) == nil && ready
	}
	if !pollingRuntimeReady(ctx, runtime, targetID) || !controlReady(control) {
		t.Fatal("exact independent role grant rejected")
	}
	if pollingRuntimeReady(ctx, runtime, "00000000-0000-4000-8000-000000000001") {
		t.Fatal("wrong target admitted")
	}
	if pollingRuntimeReady(ctx, control, targetID) || controlReady(runtime) || pollingRuntimeReady(ctx, pool, targetID) || controlReady(pool) {
		t.Fatal("cross-role or privileged fallback admitted")
	}
	exec := func(stmt string) {
		t.Helper()
		if _, err := pool.Exec(ctx, stmt); err != nil {
			t.Fatal(err)
		}
	}
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.polling_control_inventory(uuid,uuid) TO " + runtimeRole)
	if pollingRuntimeReady(ctx, runtime, targetID) {
		t.Fatal("over-granted runtime role admitted")
	}
	exec("REVOKE EXECUTE ON FUNCTION hookstride_data.polling_control_inventory(uuid,uuid) FROM " + runtimeRole)
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint) TO " + controlRole)
	if controlReady(control) {
		t.Fatal("over-granted control role admitted")
	}
	exec("REVOKE EXECUTE ON FUNCTION hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint) FROM " + controlRole)
	exec("GRANT SELECT ON hookstride_data.events TO " + runtimeRole)
	if pollingRuntimeReady(ctx, runtime, targetID) {
		t.Fatal("direct event table access admitted")
	}
	exec("REVOKE SELECT ON hookstride_data.events FROM " + runtimeRole)
	exec(fmt.Sprintf("REVOKE EXECUTE ON FUNCTION hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint) FROM %s", runtimeRole))
	if pollingRuntimeReady(ctx, runtime, targetID) {
		t.Fatal("incomplete runtime authority admitted")
	}
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint) TO " + runtimeRole)
	if !pollingRuntimeReady(ctx, runtime, targetID) || !controlReady(control) {
		t.Fatal("restoring exact grants should restore readiness")
	}
}
