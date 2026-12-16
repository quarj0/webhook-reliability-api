package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestDatabaseKeyScopePolicy(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	for _, tc := range []struct {
		name   string
		grants []string
		scope  string
		want   bool
	}{
		{"legacy", nil, "events:read", true},
		{"read", []string{"events:read"}, "events:read", true},
		{"write denied", []string{"events:read"}, "events:write", false},
		{"replay denied", []string{"events:write"}, "events:replay", false},
		{"empty", []string{}, "events:read", false},
		{"duplicate", []string{"events:read", "events:read"}, "events:read", false},
		{"unknown", []string{"events:read", "unknown"}, "events:read", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var allowed bool
			if err := pool.QueryRow(ctx,
				"SELECT hookstride_data.key_scope_allowed($1::text[], $2::text)",
				tc.grants, tc.scope,
			).Scan(&allowed); err != nil || allowed != tc.want {
				t.Fatalf("allowed=%v want=%v err=%v", allowed, tc.want, err)
			}
		})
	}
	for _, malformed := range []string{
		"ARRAY[['events:read'],['events:write']]",
		"ARRAY['events:read',NULL]",
	} {
		var allowed bool
		// These expressions are fixed SQL test fixtures, never external input.
		err := pool.QueryRow(ctx, "SELECT hookstride_data.key_scope_allowed("+malformed+
			", 'events:read')").Scan(&allowed)
		if err != nil || allowed {
			t.Fatalf("malformed grant should deny without error: allowed=%v err=%v", allowed, err)
		}
	}
	tenant := seedTenant(t, ctx, pool, 10)
	_, err := pool.Exec(ctx, `
		UPDATE hookstride_data.api_keys SET scopes=ARRAY['events:read']
		WHERE project_id=$1::uuid
	`, tenant.project)
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.Code != "23514" ||
		pgErr.ConstraintName != "go_api_key_legacy_scope_only" {
		t.Fatalf("restricted grants must stay fenced during rollout: %v", err)
	}
}
