package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestDashboardReadV3RestrictedPG(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_DASHBOARD_V3_TEST_DSN")
	if dsn == "" {
		t.Skip("disposable restricted dashboard fixture not configured")
	}
	config, err := pgxpool.ParseConfig(dsn)
	if err != nil || config.ConnConfig.Host != "127.0.0.1" ||
		config.ConnConfig.Database != "hookstride_production_fixture" ||
		config.ConnConfig.User != productionAPILogin || len(config.ConnConfig.Fallbacks) != 0 {
		t.Fatal("unexpected dashboard read fixture connection")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	pool, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	var database, login string
	if err := pool.QueryRow(ctx, "SELECT current_database(),session_user").Scan(&database, &login); err != nil ||
		database != "hookstride_production_fixture" || login != productionAPILogin {
		t.Fatal("wrong dashboard fixture identity")
	}
	s := postgresStore{pool}
	key := func(value byte) [32]byte {
		var digest [32]byte
		for i := range digest {
			digest[i] = value
		}
		return digest
	}
	own := "11000000-0000-4000-8000-000000000001"
	foreign := "11000000-0000-4000-8000-000000000002"
	digest := key(0x11)
	for _, denied := range [][32]byte{key(1), key(2), key(9), key(0xff)} {
		if _, err := s.dashboardDLQV3(ctx, denied, own, 10, 0); !errors.Is(err, errAuthorization) {
			t.Fatal("non-dashboard digest received queue")
		}
		if _, err := s.dashboardMetricsV3(ctx, denied, own, 1); !errors.Is(err, errAuthorization) {
			t.Fatal("non-dashboard digest received metrics")
		}
		if _, err := s.dashboardAnalyticsV3(ctx, denied, own, "1h"); !errors.Is(err, errAuthorization) {
			t.Fatal("non-dashboard digest received analytics")
		}
	}
	if _, err := s.dashboardDLQV3(ctx, digest, foreign, 10, 0); !errors.Is(err, errAuthorization) {
		t.Fatal("foreign project received scoped queue")
	}
	if _, err := s.dashboardAnalyticsV3(ctx, digest, foreign, "1h"); !errors.Is(err, errAuthorization) {
		t.Fatal("foreign project received scoped analytics")
	}
	if _, err := s.dashboardAnalyticsV3(ctx, digest, own, "361d"); !errors.Is(err, errAuthorization) {
		t.Fatal("invalid window accepted")
	}
	ids := []string{}
	for _, offset := range []int64{0, 3, 6} {
		page, err := s.dashboardDLQV3(ctx, digest, own, 3, offset)
		if err != nil || page.Count != 7 {
			t.Fatalf("wrong actionable count: %d %v", page.Count, err)
		}
		var rows []map[string]json.RawMessage
		if json.Unmarshal(page.Results, &rows) != nil {
			t.Fatal("invalid queue")
		}
		for _, row := range rows {
			if string(row["status"]) != `"failed"` || string(row["transport"]) != `"http"` || row["payload"] != nil {
				t.Fatal("queue lost actionability or exposed payload")
			}
			if string(row["id"]) == `"77000000-0000-4000-8000-000000000012"` &&
				(string(row["last_http_status"]) != "null" || string(row["last_error"]) != `"unknown"`) {
				t.Fatal("invalid historical attempt diagnostic exposed")
			}
			ids = append(ids, string(row["id"]))
		}
	}
	expected := []string{
		`"77000000-0000-4000-8000-000000000015"`,
		`"77000000-0000-4000-8000-000000000012"`,
		`"77000000-0000-4000-8000-000000000010"`,
		`"77000000-0000-4000-8000-000000000008"`,
		`"77000000-0000-4000-8000-000000000007"`,
		`"77000000-0000-4000-8000-000000000006"`,
		`"77000000-0000-4000-8000-000000000004"`,
	}
	if len(ids) != len(expected) {
		t.Fatal("queue cardinality differs")
	}
	for i := range ids {
		if ids[i] != expected[i] {
			t.Fatal("queue lost exact stable scoped lineage ordering")
		}
	}
	raw, err := s.dashboardMetricsV3(ctx, digest, own, 1)
	var m struct {
		Failed           int64      `json:"failed"`
		ActionableFailed int64      `json:"actionable_failed"`
		OldestDue        *time.Time `json:"oldest_due"`
	}
	if err != nil || json.Unmarshal(raw, &m) != nil || m.Failed != 10 || m.ActionableFailed != 7 || m.OldestDue == nil ||
		time.Since(*m.OldestDue) < time.Minute {
		t.Fatalf("historic failures or actionable count changed: %+v %v", m, err)
	}
	if _, err := s.dashboardMetricsV3(ctx, digest, own, 30); err != nil {
		t.Fatal("current Team 30-day history refused", err)
	}
	free := "11000000-0000-4000-8000-000000000007"
	if _, err := s.dashboardMetricsV3(ctx, key(0x77), free, 1); err != nil {
		t.Fatal("Free basic history refused", err)
	}
	if _, err := s.dashboardMetricsV3(ctx, key(0x77), free, 30); !errors.Is(err, errAuthorization) {
		t.Fatal("Free digest bypassed Team 30-day authorization")
	}
	raw, err = s.dashboardAnalyticsV3(ctx, digest, own, "1h")
	var analytics struct {
		Current struct {
			Latency struct {
				Dispatch struct {
					Samples   int     `json:"samples"`
					P95       float64 `json:"p95"`
					Histogram []struct {
						Count int `json:"count"`
					} `json:"histogram"`
				} `json:"dispatch_ms"`
			} `json:"latency"`
		} `json:"current"`
	}
	if err != nil || json.Unmarshal(raw, &analytics) != nil ||
		analytics.Current.Latency.Dispatch.Samples != 2 || analytics.Current.Latency.Dispatch.P95 != 75 ||
		len(analytics.Current.Latency.Dispatch.Histogram) != 10 {
		t.Fatalf("actual histogram mismatch: %v", err)
	}
	hist := analytics.Current.Latency.Dispatch.Histogram
	if hist[2].Count != 1 || hist[3].Count != 1 {
		t.Fatal("histogram fabricated or wrong actual boundaries")
	}
	var target string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&target); err != nil {
		t.Fatal(err)
	}
	makeScope := func(suffix int) dashboardAllowanceScopeV3 {
		id := func(prefix string) string { return fmt.Sprintf("%s000000-0000-4000-8000-%012d", prefix, suffix) }
		project := id("11")
		sum := sha256.Sum256([]byte(project))
		return dashboardAllowanceScopeV3{
			project: project, workspace: id("44"), allocation: id("55"), target: target,
			handoff: id("66"), scopeHash: hex.EncodeToString(sum[:]), epoch: 1,
		}
	}
	for _, fixture := range []struct{ suffix, units int }{{1, 13}, {7, 2}, {6, 6}} {
		scope := makeScope(fixture.suffix)
		for i := 0; i < 2; i++ {
			allowance, err := s.dashboardAllowanceV3(ctx, key(byte(fixture.suffix*17)), scope)
			if err != nil || allowance.Allocated != 1000 || allowance.Consumed != int64(fixture.units) ||
				allowance.ScopeHash != scope.scopeHash || allowance.ObservedAt.IsZero() {
				t.Fatalf("committed allowance mismatch or read mutated counter: %d %v", fixture.suffix, err)
			}
		}
		if _, err := s.dashboardAllowanceV3(ctx, key(1), scope); !errors.Is(err, errAuthorization) {
			t.Fatal("customer digest received workspace allowance")
		}
	}
	baseScope := makeScope(1)
	for _, mutate := range []func(*dashboardAllowanceScopeV3){
		func(a *dashboardAllowanceScopeV3) { a.workspace = makeScope(7).workspace },
		func(a *dashboardAllowanceScopeV3) { a.target = makeScope(7).workspace },
		func(a *dashboardAllowanceScopeV3) { a.handoff = makeScope(7).handoff },
		func(a *dashboardAllowanceScopeV3) { a.epoch = 2 },
		func(a *dashboardAllowanceScopeV3) { a.scopeHash = makeScope(7).scopeHash },
	} {
		wrong := baseScope
		mutate(&wrong)
		if _, err := s.dashboardAllowanceV3(ctx, digest, wrong); !errors.Is(err, errAuthorization) {
			t.Fatal("foreign/stale allowance authority accepted")
		}
	}
	posture, err := s.dashboardPostureV3(ctx, digest, own, baseScope.handoff)
	if err != nil || posture.RuntimeVerification != "not_attested" || posture.ObservedAt != nil {
		t.Fatal("no worker observation was fabricated")
	}
	if _, err := s.dashboardPostureV3(ctx, digest, own, makeScope(7).handoff); !errors.Is(err, errAuthorization) {
		t.Fatal("wrong handoff received posture")
	}
	if _, err := s.dashboardPostureV3(ctx, key(1), own, baseScope.handoff); !errors.Is(err, errAuthorization) {
		t.Fatal("customer digest received private posture")
	}
	var direct int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.events").Scan(&direct); err == nil {
		t.Fatal("restricted reader acquired direct event access")
	}
	var ready bool
	if err := pool.QueryRow(ctx, "SELECT hookstride_data.api_contract_ready_v3()").Scan(&ready); err != nil || !ready {
		t.Fatal("complete restricted V3 authority refused")
	}
	// Verify actual fresh authorization after the query, not only at entry.
	admin, err := pgxpool.ParseConfig(os.Getenv("DATABASE_URL"))
	if err != nil || admin.ConnConfig.Host != "127.0.0.1" ||
		admin.ConnConfig.Database != database || admin.ConnConfig.User != "ci" {
		t.Fatal("unexpected disposable admin")
	}
	adminPool, err := pgxpool.NewWithConfig(ctx, admin)
	if err != nil {
		t.Fatal(err)
	}
	defer adminPool.Close()
	var targetConsumed int64
	var sourceObserved *int64
	if err := adminPool.QueryRow(ctx, "SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1::uuid", baseScope.allocation).Scan(&targetConsumed); err != nil || targetConsumed != 13 {
		t.Fatal("workspace allowance read changed target accounting")
	}
	if err := adminPool.QueryRow(ctx, "SELECT observed_consumed FROM public.billing_workspacegoallocation WHERE id=$1::uuid", baseScope.allocation).Scan(&sourceObserved); err != nil || sourceObserved != nil {
		t.Fatal("workspace allowance read wrote source accounting")
	}
	if _, err := adminPool.Exec(ctx, "UPDATE public.billing_workspacegoallocation SET project_ids=jsonb_build_array($1::text) WHERE id=$2::uuid", foreign, baseScope.allocation); err != nil {
		t.Fatal(err)
	}
	if _, err := s.dashboardAllowanceV3(ctx, digest, baseScope); !errors.Is(err, errAuthorization) {
		t.Fatal("changed source roster accepted")
	}
	if _, err := adminPool.Exec(ctx, "UPDATE public.billing_workspacegoallocation SET project_ids=jsonb_build_array($1::text) WHERE id=$2::uuid", own, baseScope.allocation); err != nil {
		t.Fatal(err)
	}
	if _, err := adminPool.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET plan_code='free' WHERE id='88000000-0000-4000-8000-000000000001'"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.dashboardAnalyticsV3(ctx, digest, own, "1h"); !errors.Is(err, errAuthorization) {
		t.Fatal("generic dashboard digest bypassed paid source authority")
	}
	if _, err := s.dashboardDLQV3(ctx, digest, own, 3, 0); err != nil {
		t.Fatal("Basic queue improperly depends on paid authority")
	}
	if _, err := adminPool.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET plan_code='team' WHERE id='88000000-0000-4000-8000-000000000001'"); err != nil {
		t.Fatal(err)
	}
	_, err = s.dashboardV3Read(ctx, digest, own, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			var data, authority json.RawMessage
			var invalid bool
			if err := tx.QueryRow(ctx, `SELECT snapshot,invalid_state,authority FROM hookstride_data.api_advanced_analytics_v3($1,$2::uuid,'1h')`, digest[:], own).Scan(&data, &invalid, &authority); err != nil {
				return nil, 0, nil, err
			}
			if invalid {
				return nil, 0, nil, errors.New("unexpected fixture state")
			}
			if _, err := adminPool.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET current_period_end=statement_timestamp()-interval '1 second' WHERE id='88000000-0000-4000-8000-000000000001'"); err != nil {
				return nil, 0, nil, err
			}
			return data, 90, authority, nil
		})
	if !errors.Is(err, errAuthorization) {
		t.Fatal("expired/rotated paid authority released analytics")
	}
	if _, err := adminPool.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET current_period_end=statement_timestamp()+interval '1 day' WHERE id='88000000-0000-4000-8000-000000000001'"); err != nil {
		t.Fatal(err)
	}
	_, err = s.dashboardV3Read(ctx, digest, own, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			var data, authority json.RawMessage
			var retention int
			if err := tx.QueryRow(ctx, "SELECT to_jsonb(s),authority,entitlement_retention_days FROM hookstride_data.api_dashboard_metrics_v3($1,$2::uuid,30) s", digest[:], own).Scan(&data, &authority, &retention); err != nil {
				return nil, 0, nil, err
			}
			if _, err := adminPool.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET current_period_end=statement_timestamp()-interval '1 second' WHERE id='88000000-0000-4000-8000-000000000001'"); err != nil {
				return nil, 0, nil, err
			}
			return data, retention, authority, nil
		})
	if !errors.Is(err, errAuthorization) {
		t.Fatal("expired paid authority released 30-day metrics")
	}
	if _, err := adminPool.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET current_period_end=statement_timestamp()+interval '1 day' WHERE id='88000000-0000-4000-8000-000000000001'"); err != nil {
		t.Fatal(err)
	}

	_, err = s.dashboardV3Read(ctx, digest, own, 2*time.Second,
		func(ctx context.Context, tx pgx.Tx) (json.RawMessage, int, json.RawMessage, error) {
			var raw json.RawMessage
			if err := tx.QueryRow(ctx, `SELECT results FROM hookstride_data.api_actionable_dead_letters_v3($1,$2::uuid,3,0)`, digest[:], own).Scan(&raw); err != nil {
				return nil, 0, nil, err
			}
			if _, err := adminPool.Exec(ctx, "DELETE FROM hookstride_data.dashboard_read_keys WHERE digest=$1 AND project_id=$2::uuid", digest[:], own); err != nil {
				return nil, 0, nil, err
			}
			return raw, 0, nil, nil
		})
	if !errors.Is(err, errAuthorization) {
		t.Fatal("revoked dashboard read scope was released")
	}
}
