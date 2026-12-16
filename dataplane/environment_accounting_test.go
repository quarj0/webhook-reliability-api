package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestNonProductionCannotUseLegacyWorkspaceAccounting(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)

	// Model a future schema activation within a rolled-back transaction.
	// Neither this change nor the synthetic environment is committed.
	if _, err := tx.Exec(ctx, `
		ALTER TABLE hookstride_data.projects
		DROP CONSTRAINT go_project_environment_production_only
	`); err != nil {
		t.Fatal(err)
	}
	if _, err := tx.Exec(ctx, `
		UPDATE hookstride_data.projects SET environment='testing' WHERE id=$1::uuid
	`, tenant.project); err != nil {
		t.Fatal(err)
	}
	// Unmapped projects previously fell through to pilot accounting.
	_, err = tx.Exec(ctx, `
		INSERT INTO hookstride_data.monthly_usage (project_id, month, accepted)
		VALUES ($1::uuid, date_trunc('month', now())::date, 1)
	`, tenant.project)
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.Code != "HSB02" {
		t.Fatalf("Testing must not reach legacy accounting: %v", err)
	}
}
