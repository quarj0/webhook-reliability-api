package main

import (
	"crypto/sha256"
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
		{"legacy bulk replay", nil, admissionBulkReplayScope, true},
		{"single replay does not imply bulk", []string{"events:replay"}, admissionBulkReplayScope, false},
		{"standalone bulk grant", []string{admissionBulkReplayScope}, admissionBulkReplayScope, true},
		{"bulk does not imply single", []string{admissionBulkReplayScope}, admissionReplayScope, false},
		{"legacy unknown operation denied", nil, "unknown", false},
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
	// Rehearse the previous image's unchanged view definition against the
	// upgraded schema. PostgreSQL rejects removing a column via REPLACE.
	if _, err := pool.Exec(ctx, `
		CREATE OR REPLACE VIEW hookstride_data.history_keys AS
		    SELECT digest, project_id, expires_at, revoked_at FROM hookstride_data.api_keys
		    UNION ALL
		    SELECT digest, project_id, NULL::timestamptz, NULL::timestamptz
		    FROM hookstride_data.dashboard_read_keys
	`); err != nil {
		t.Fatalf("previous history view initializer must remain compatible: %v", err)
	}
	var legacyColumns, scopedColumns int
	if err := pool.QueryRow(ctx, `
		SELECT
		    count(*) FILTER (WHERE table_name='history_keys'),
		    count(*) FILTER (WHERE table_name='scoped_history_keys')
		FROM information_schema.columns WHERE table_schema='hookstride_data'
	`).Scan(&legacyColumns, &scopedColumns); err != nil ||
		legacyColumns != 4 || scopedColumns != 5 {
		t.Fatalf("history view shapes: legacy=%d scoped=%d err=%v",
			legacyColumns, scopedColumns, err)
	}
	var legacy, scoped int
	if err := pool.QueryRow(ctx, `
		SELECT
		    (SELECT count(*) FROM hookstride_data.history_keys WHERE project_id=$1::uuid),
		    (SELECT count(*) FROM hookstride_data.scoped_history_keys WHERE project_id=$1::uuid
		        AND hookstride_data.key_scope_allowed(scopes, 'events:read'))
	`, tenant.project).Scan(&legacy, &scoped); err != nil || legacy != 1 || scoped != 1 {
		t.Fatalf("history credential parity: legacy=%d scoped=%d err=%v", legacy, scoped, err)
	}
	// Dashboard credentials use a distinct audience and explicit read grants.
	dashboard := sha256.Sum256([]byte("dashboard-scope-fixture:" + tenant.project))
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.dashboard_read_keys(project_id, digest) VALUES($1::uuid, $2)
	`, tenant.project, dashboard[:]); err != nil {
		t.Fatal(err)
	}
	var events, metrics, writes, replay bool
	if err := pool.QueryRow(ctx, `
		SELECT hookstride_data.key_scope_allowed(scopes, 'events:read'),
		       hookstride_data.key_scope_allowed(scopes, 'metrics:read'),
		       hookstride_data.key_scope_allowed(scopes, 'events:write'),
		       hookstride_data.key_scope_allowed(scopes, 'events:replay')
		FROM hookstride_data.scoped_history_keys WHERE digest = $1 AND project_id = $2::uuid
	`, dashboard[:], tenant.project).Scan(&events, &metrics, &writes, &replay); err != nil ||
		!events || !metrics || writes || replay {
		t.Fatalf("unexpected dashboard grant policy: events=%v metrics=%v writes=%v replay=%v err=%v", events, metrics, writes, replay, err)
	}
	if _, err := pool.Exec(ctx, `
		UPDATE hookstride_data.projects SET config_expires_at = clock_timestamp() + interval '1 minute'
		WHERE id = $1::uuid
	`, tenant.project); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{db: pool}
	if err := store.authorizeDeliveryPreview(ctx, dashboard, tenant.project); err != nil {
		t.Fatalf("same-project dashboard preview must remain available: %v", err)
	}
	if err := initializeSchema(ctx, pool); err != nil {
		t.Fatalf("new initializer must work after previous view initializer: %v", err)
	}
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
