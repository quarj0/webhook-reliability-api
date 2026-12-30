package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// Explicitly opt-in only to a disposable loopback fixture. Never use a live DSN.
func TestTimingExportRestrictedPG(t *testing.T) {
	dsn := os.Getenv("HOOKSTRIDE_TIMING_TEST_DSN")
	if dsn == "" {
		t.Skip("disposable restricted timing fixture not configured")
	}
	config, err := pgxpool.ParseConfig(dsn)
	if err != nil || config.ConnConfig.Host != "127.0.0.1" ||
		config.ConnConfig.Database != "hookstride_production_fixture" ||
		config.ConnConfig.User != productionAPILogin || len(config.ConnConfig.Fallbacks) != 0 {
		t.Fatal("unexpected timing fixture connection")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	pool, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	var database, login string
	if err := pool.QueryRow(ctx, "SELECT current_database(),session_user").Scan(&database, &login); err != nil ||
		database != "hookstride_production_fixture" || login != productionAPILogin {
		t.Fatal("wrong actual timing fixture session")
	}
	store := postgresStore{pool}
	key := func(value byte) [32]byte {
		var digest [32]byte
		for i := range digest {
			digest[i] = value
		}
		return digest
	}
	scoped := key(0x11) // exact fixture dashboard digest
	for _, denied := range [][32]byte{key(1), key(2), key(9), key(0xff)} {
		if _, err := store.exportTimingV2(ctx, denied, eventListOptions{eventType: "fixture.adapter"}, true); !errors.Is(err, errAuthorization) {
			t.Fatal("non-dashboard digest received export or changed error")
		}
	}
	export, err := store.exportTimingV2(ctx, scoped, eventListOptions{eventType: "fixture.adapter"}, true)
	if err != nil || export.Truncated || len(export.Results) != 17 {
		t.Fatalf("restricted detailed export count=%d truncated=%v err=%v", len(export.Results), export.Truncated, err)
	}
	for index, row := range export.Results {
		var record struct {
			ID       string          `json:"id"`
			Payload  json.RawMessage `json:"payload"`
			Attempts json.RawMessage `json:"attempts"`
		}
		expected := fmt.Sprintf("55000000-0000-4000-8000-%012d", 17-index)
		if json.Unmarshal(row, &record) != nil || record.ID != expected || record.Payload == nil || record.Attempts == nil {
			t.Fatal("restricted export lost ordered own record or detail")
		}
	}
	large, err := store.exportTimingV2(ctx, scoped, eventListOptions{eventType: "fixture.large"}, true)
	if err != nil || !large.Truncated || len(large.Results) == 0 || len(large.Results) >= 40 {
		t.Fatalf("large export escaped bound: count=%d truncated=%v err=%v", len(large.Results), large.Truncated, err)
	}
	budgetUsed := 0
	for _, row := range large.Results {
		encoded, err := json.Marshal(row)
		if err != nil {
			t.Fatal(err)
		}
		budgetUsed += len(encoded) + 1
	}
	if budgetUsed > maxExportRecordBytes {
		t.Fatal("actual encoded cap exceeded")
	}
	summaries, err := store.exportTimingV2(ctx, scoped, eventListOptions{eventType: "fixture.large"}, false)
	if err != nil || summaries.Truncated || len(summaries.Results) != 40 {
		t.Fatal("restricted summary export missing")
	}
	for _, row := range summaries.Results {
		var record map[string]json.RawMessage
		if json.Unmarshal(row, &record) != nil || record["payload"] != nil || record["attempts"] != nil {
			t.Fatal("summary export disclosed payload/details")
		}
	}
	var direct int
	if err := pool.QueryRow(ctx, "SELECT count(observed_dns_us) FROM hookstride_data.delivery_attempts").Scan(&direct); err == nil {
		t.Fatal("restricted export role read timing table directly")
	}
}
