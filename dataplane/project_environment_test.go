package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestProjectExecutionEnvironmentFoundation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)

	// Legacy publishers omit environment. Reinitializing the additive schema
	// must preserve the existing project and its Production identity.
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatal(err)
	}
	var environment string
	if err := pool.QueryRow(ctx, `
		SELECT environment FROM hookstride_data.projects WHERE id=$1::uuid
	`, tenant.project).Scan(&environment); err != nil || environment != "production" {
		t.Fatalf("legacy project environment=%q: %v", environment, err)
	}

	for _, value := range []string{"testing", "unknown"} {
		t.Run(value, func(t *testing.T) {
			_, err := pool.Exec(ctx, `
				INSERT INTO hookstride_data.projects (id, environment)
				VALUES (gen_random_uuid(), $1)
			`, value)
			var pgErr *pgconn.PgError
			if !errors.As(err, &pgErr) || pgErr.Code != "23514" ||
				pgErr.ConstraintName != "go_project_environment_production_only" {
				t.Fatalf("nonproduction insert must fail the environment constraint: %v", err)
			}
			_, err = pool.Exec(ctx, `
				UPDATE hookstride_data.projects SET environment=$2 WHERE id=$1::uuid
			`, tenant.project, value)
			pgErr = nil
			if !errors.As(err, &pgErr) || pgErr.Code != "23514" ||
				pgErr.ConstraintName != "go_project_environment_production_only" {
				t.Fatalf("environment mutation must fail the environment constraint: %v", err)
			}
		})
	}
	if err := pool.QueryRow(ctx, `
		SELECT environment FROM hookstride_data.projects WHERE id=$1::uuid
	`, tenant.project).Scan(&environment); err != nil || environment != "production" {
		t.Fatalf("existing project changed: environment=%q: %v", environment, err)
	}
}
