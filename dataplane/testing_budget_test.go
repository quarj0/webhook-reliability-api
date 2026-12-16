package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestTestingBudgetIsolation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	production := seedTenant(t, ctx, pool, 10)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)

	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := tx.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	reject := func(query, code string, args ...any) {
		t.Helper()
		exec("SAVEPOINT rejected")
		_, err := tx.Exec(ctx, query, args...)
		exec("ROLLBACK TO SAVEPOINT rejected")
		exec("RELEASE SAVEPOINT rejected")
		var pgErr *pgconn.PgError
		if !errors.As(err, &pgErr) || pgErr.Code != code {
			t.Fatalf("expected SQLSTATE %s, got %v", code, err)
		}
	}
	var workspace string
	if err := tx.QueryRow(ctx, "SELECT gen_random_uuid()::text").Scan(&workspace); err != nil {
		t.Fatal(err)
	}
	const bind = "INSERT INTO hookstride_data.testing_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)"
	const reserve = "SELECT hookstride_data.reserve_testing_intake($1::uuid,$2)"
	reject(bind, "23503", production.project, workspace)
	reject(reserve, "HSB02", production.project, 1)
	// Relax the activation fence only within this rollback-only fixture.
	exec("ALTER TABLE hookstride_data.projects DROP CONSTRAINT go_project_environment_production_only")
	newTesting := func() string {
		t.Helper()
		var id string
		if err := tx.QueryRow(ctx, `
			INSERT INTO hookstride_data.projects(id,environment)
			VALUES(gen_random_uuid(),'testing') RETURNING id::text
		`).Scan(&id); err != nil {
			t.Fatal(err)
		}
		exec(bind, id, workspace)
		return id
	}
	first, second := newTesting(), newTesting()
	reject(reserve, "HSB02", first, 1)
	exec(`INSERT INTO hookstride_data.testing_intake_grants(workspace_id,month,allocated,expires_at)
		VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,3,now()+interval '1 hour')`, workspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
		VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,10,now()+interval '1 hour')`, workspace)
	check := func(project string, units, want int64) {
		t.Helper()
		var remaining int64
		if err := tx.QueryRow(ctx, reserve, project, units).Scan(&remaining); err != nil || remaining != want {
			t.Fatalf("remaining=%d want=%d err=%v", remaining, want, err)
		}
	}
	reject(reserve, "22023", first, 0)
	check(first, 1, 2)
	exec("SAVEPOINT rollback_intake")
	check(second, 2, 0)
	exec("ROLLBACK TO SAVEPOINT rollback_intake")
	exec("RELEASE SAVEPOINT rollback_intake")
	check(second, 2, 0)
	reject(reserve, "HS429", first, 1)
	var consumed int64
	if err := tx.QueryRow(ctx, `
		SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1::uuid
	`, workspace).Scan(&consumed); err != nil || consumed != 0 {
		t.Fatalf("production consumption=%d err=%v", consumed, err)
	}
	exec("UPDATE hookstride_data.testing_intake_grants SET expires_at=now()-interval '1 minute' WHERE workspace_id=$1::uuid", workspace)
	reject(reserve, "HSB02", first, 1)
}
