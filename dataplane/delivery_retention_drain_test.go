package main

import (
	"context"
	"errors"
	"reflect"
	"testing"
)

func TestRetentionDrainFairBoundedAndIsolatesErrors(t *testing.T) {
	var visits []string
	counts := map[string]int{}
	pruneHistoryPage(context.Background(), []string{"busy", "quiet", "failed", "receipts"}, func(ctx context.Context, project string) (int64, int64, error) {
		if _, ok := ctx.Deadline(); !ok {
			t.Fatal("transaction not bounded")
		}
		visits = append(visits, project)
		counts[project]++
		switch project {
		case "busy":
			return historyPruneBatchThreshold, 0, nil
		case "quiet":
			return 1, 1, nil
		case "failed":
			return 0, 0, errors.New("fixture")
		case "receipts":
			if counts[project] == 1 {
				return 0, historyPruneBatchThreshold, nil
			}
		}
		return 0, 0, nil
	})
	want := []string{"busy", "quiet", "failed", "receipts", "busy", "receipts"}
	for i := 2; i < historyPruneMaxRounds; i++ {
		want = append(want, "busy")
	}
	if !reflect.DeepEqual(visits, want) {
		t.Fatalf("visits=%v want=%v", visits, want)
	}
}

func TestRetentionDrainStopsOnCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	n := 0
	pruneHistoryPage(ctx, []string{"one", "two"}, func(context.Context, string) (int64, int64, error) {
		n++
		cancel()
		return historyPruneBatchThreshold, 0, nil
	})
	if n != 1 {
		t.Fatalf("visited %d", n)
	}
}

func TestRetentionDrainRemovesBacklogBeyondOneBatchWithoutCrossingScope(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 1000)
	foreign := seedTenant(t, ctx, pool, 1000)
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,status,created_at)
		SELECT $1::uuid,$2::uuid,'expired','{}'::jsonb,'delivered',now()-interval '8 days'
		FROM generate_series(1,751)
	`, tenant.project, tenant.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,status,created_at)
		VALUES
		($1::uuid,$2::uuid,'pending','{}','pending',now()-interval '8 days'),
		($1::uuid,$2::uuid,'recent','{}','delivered',now()-interval '6 days'),
		($1::uuid,$2::uuid,'held','{}','held_for_credits',now()-interval '8 days'),
		($3::uuid,$4::uuid,'foreign','{}','delivered',now()-interval '8 days')
	`, tenant.project, tenant.endpoints[0], foreign.project, foreign.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	// An old terminal event with queued/leased work or a recent completion
	// still has a retention dependency. The repeated sweeps must keep both.
	if _, err := pool.Exec(ctx, `
		WITH queued AS (
			INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,status,created_at)
			VALUES($1::uuid,$2::uuid,'queued-terminal','{}','failed',now()-interval '8 days')
			RETURNING id
		)
		INSERT INTO hookstride_data.delivery_outbox(event_id,scope_project,scope_destination,lease_token)
		SELECT id,$1::uuid,$2::uuid,gen_random_uuid() FROM queued
	`, tenant.project, tenant.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
		WITH finished AS (
			INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload,status,created_at)
			VALUES($1::uuid,$2::uuid,'recent-completion','{}','delivered',now()-interval '8 days')
			RETURNING id
		)
		INSERT INTO hookstride_data.delivery_attempts(event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us)
		SELECT id,1,'delivered',0,0 FROM finished
	`, tenant.project, tenant.endpoints[0]); err != nil {
		t.Fatal(err)
	}
	var deleted int64
	pruneHistoryPage(ctx, []string{tenant.project}, func(c context.Context, p string) (int64, int64, error) {
		n, r, err := pruneDeliveryHistory(c, pool, p)
		deleted += n
		if err != nil {
			t.Errorf("prune: %v", err)
		}
		return n, r, err
	})
	if deleted != 751 {
		t.Fatalf("removed %d of 751", deleted)
	}
	var kept int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.events WHERE project_id IN($1::uuid,$2::uuid)`, tenant.project, foreign.project).Scan(&kept); err != nil || kept != 6 {
		t.Fatalf("kept=%d err=%v", kept, err)
	}
}
