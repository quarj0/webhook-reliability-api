package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestProductionWorkspaceRateRestrictedPG(t *testing.T) {
	apiDSN := os.Getenv("HOOKSTRIDE_WORKSPACE_RATE_TEST_API_DSN")
	publisherDSN := os.Getenv("HOOKSTRIDE_WORKSPACE_RATE_TEST_PUBLISHER_DSN")
	if apiDSN == "" || publisherDSN == "" {
		t.Skip("disposable workspace rate fixture not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	open := func(dsn, role string) *pgxpool.Pool {
		t.Helper()
		cfg, err := pgxpool.ParseConfig(dsn)
		if err != nil || cfg.ConnConfig.Host != "127.0.0.1" ||
			cfg.ConnConfig.Database != "hookstride_production_fixture" ||
			cfg.ConnConfig.User != role || len(cfg.ConnConfig.Fallbacks) != 0 {
			t.Fatal("unexpected workspace rate fixture connection")
		}
		pool, err := pgxpool.NewWithConfig(ctx, cfg)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(pool.Close)
		var db, login string
		if err := pool.QueryRow(ctx, "SELECT current_database(),session_user").Scan(&db, &login); err != nil ||
			db != "hookstride_production_fixture" || login != role {
			t.Fatal("wrong workspace rate fixture identity")
		}
		return pool
	}
	apiPool := open(apiDSN, productionAPILogin)
	publisher := open(publisherDSN, "hookstride_prod_go_publisher")
	admin := open(os.Getenv("DATABASE_URL"), "ci")
	s := postgresStore{apiPool}
	id := func(prefix string, suffix int) string {
		return fmt.Sprintf("%s000000-0000-4000-8000-%012d", prefix, suffix)
	}
	key := func(value byte) [32]byte {
		var d [32]byte
		for i := range d {
			d[i] = value
		}
		return d
	}
	var target string
	if err := admin.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&target); err != nil {
		t.Fatal(err)
	}
	stampSQL := "SELECT hookstride_data.publisher_stamp_workspace_event_rate_v1($1::uuid,$2::uuid,$3::uuid,$4::uuid)"
	stamp := func(suffix int) {
		t.Helper()
		var ok bool
		if err := publisher.QueryRow(ctx, stampSQL,
			id("44", suffix), id("55", suffix), target, id("66", suffix)).Scan(&ok); err != nil || !ok {
			t.Fatalf("exact commissioned workspace cannot stamp rate: %d %v", suffix, err)
		}
	}
	var ok bool
	if err := publisher.QueryRow(ctx, stampSQL, id("44", 7), id("55", 6), target, id("66", 7)).Scan(&ok); err == nil {
		t.Fatal("foreign reservation stamped rate")
	}
	if err := apiPool.QueryRow(ctx, stampSQL, id("44", 7), id("55", 7), target, id("66", 7)).Scan(&ok); err == nil {
		t.Fatal("API can stamp workspace authority")
	}
	for _, suffix := range []int{1, 6, 7} {
		stamp(suffix)
	}
	for _, pool := range []*pgxpool.Pool{apiPool, publisher} {
		var count int
		if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.workspace_event_rates").Scan(&count); err == nil {
			t.Fatal("runtime acquired direct rate table access")
		}
		if _, err := pool.Exec(ctx, "UPDATE hookstride_data.workspace_event_rates SET next_at='-infinity'"); err == nil {
			t.Fatal("runtime can reset virtual debt")
		}
	}
	for _, item := range []struct {
		suffix, want int
	}{{1, 100}, {6, 50}, {7, 10}} {
		var rate int
		if err := admin.QueryRow(ctx, "SELECT events_per_second FROM hookstride_data.workspace_event_rates WHERE workspace_id=$1::uuid", id("44", item.suffix)).Scan(&rate); err != nil || rate != item.want {
			t.Fatal("wrong authoritative plan rate", item.suffix, rate, err)
		}
	}
	for _, item := range []struct {
		digest  [32]byte
		project string
		count   int
	}{
		{key(1), id("11", 1), 1}, // read-only
		{key(6), id("11", 7), 1}, // foreign credential
		{key(7), id("11", 1), 1}, // revoked
		{key(8), id("11", 1), 1}, // expired
		{key(0xb7), id("11", 7), 0},
		{key(0xb7), id("11", 7), maxFanout + 1},
	} {
		if _, err := s.takeProductionWorkspaceEvents(ctx, item.digest, item.project, item.count); !errors.Is(err, errAuthorization) {
			t.Fatal("invalid traffic authority accepted")
		}
	}
	// Free has a shared 50-event burst; two sibling requests of 25 fill it.
	// Concurrent requests cannot oversubscribe either project or reset debt.
	type result struct {
		delay int
		err   error
	}
	out := make(chan result, 4)
	var wg sync.WaitGroup
	start := make(chan struct{})
	for i := 0; i < 4; i++ {
		wg.Add(1)
		go func(index int) {
			defer wg.Done()
			<-start
			suffix := 7 + index%2
			delay, err := s.takeProductionWorkspaceEvents(ctx, key(byte(0xb0+suffix)), id("11", suffix), maxFanout)
			out <- result{delay, err}
		}(i)
	}
	close(start)
	wg.Wait()
	close(out)
	accepted, limited := 0, 0
	for r := range out {
		if r.err != nil {
			t.Fatal("concurrent rate query failed", r.err)
		}
		if r.delay == 0 {
			accepted++
		} else if r.delay >= 1 {
			limited++
		}
	}
	if accepted != 2 || limited != 2 {
		t.Fatal("shared weighted burst oversubscribed", accepted, limited)
	}
	if delay, err := s.takeProductionWorkspaceEvents(ctx, key(0xb6), id("11", 6), maxFanout); err != nil || delay != 0 {
		t.Fatal("Free debt blocked foreign Flex workspace", delay, err)
	}
	if delay, err := s.takeProductionWorkspaceEvents(ctx, key(6), id("11", 1), maxFanout); err != nil || delay != 0 {
		t.Fatal("Free debt blocked foreign Team workspace", delay, err)
	}
	var before, after time.Time
	if err := admin.QueryRow(ctx, "SELECT next_at FROM hookstride_data.workspace_event_rates WHERE workspace_id=$1::uuid", id("44", 7)).Scan(&before); err != nil {
		t.Fatal(err)
	}
	if _, err := admin.Exec(ctx, "UPDATE hookstride_data.projects SET config_generation=config_generation+1 WHERE id=$1::uuid", id("11", 8)); err != nil {
		t.Fatal(err)
	}
	if _, err := s.takeProductionWorkspaceEvents(ctx, key(0xb7), id("11", 7), 1); err == nil {
		t.Fatal("old publisher generation passed exact workspace rate")
	}
	stamp(7)
	if err := admin.QueryRow(ctx, "SELECT next_at FROM hookstride_data.workspace_event_rates WHERE workspace_id=$1::uuid", id("44", 7)).Scan(&after); err != nil || !after.Equal(before) {
		t.Fatal("publisher reset shared debt", err)
	}
	if _, err := admin.Exec(ctx, "UPDATE public.controlplane_projectsubscription SET current_period_end=clock_timestamp()-interval '1 second' WHERE id=$1::uuid", id("88", 1)); err != nil {
		t.Fatal(err)
	}
	if _, err := s.takeProductionWorkspaceEvents(ctx, key(6), id("11", 1), 1); err == nil {
		t.Fatal("expired Team plan retained stale high rate")
	}
	stamp(1)
	var downgraded int
	if err := admin.QueryRow(ctx, "SELECT events_per_second FROM hookstride_data.workspace_event_rates WHERE workspace_id=$1::uuid", id("44", 1)).Scan(&downgraded); err != nil || downgraded != 10 {
		t.Fatal("fresh authority did not downgrade stale rate", downgraded, err)
	}
	if _, err := admin.Exec(ctx, "UPDATE public.billing_workspacegoallocation SET refund_seal_requested_at=clock_timestamp() WHERE id=$1::uuid", id("55", 7)); err != nil {
		t.Fatal(err)
	}
	if _, err := s.takeProductionWorkspaceEvents(ctx, key(0xb8), id("11", 8), 1); err == nil {
		t.Fatal("sealed source permitted traffic rate")
	}
	var committed int64
	var observed *int64
	for _, item := range []struct{ suffix, expected int }{{1, 13}, {6, 6}, {7, 2}} {
		if err := admin.QueryRow(ctx, "SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1::uuid", id("55", item.suffix)).Scan(&committed); err != nil || committed != int64(item.expected) {
			t.Fatal("rate consumed commercial units", item.suffix, err)
		}
		if err := admin.QueryRow(ctx, "SELECT observed_consumed FROM public.billing_workspacegoallocation WHERE id=$1::uuid", id("55", item.suffix)).Scan(&observed); err != nil || observed != nil {
			t.Fatal("rate changed source accounting", item.suffix, err)
		}
	}
}
