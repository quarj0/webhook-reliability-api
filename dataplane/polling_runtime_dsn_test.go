package main

import (
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"
)

func TestPollingRuntimeDSNPolicy(t *testing.T) {
	for _, raw := range []string{
		"", "host=127.0.0.1 dbname=testing user=fixture password=fixture",
		"postgresql://fixture:fixture@remote.example/db?sslmode=require",
		"postgresql://fixture:fixture@remote.example/db?sslmode=disable",
		"postgresql://fixture:fixture@remote.example/db?sslmode=verify-full&hostaddr=127.0.0.1",
		"postgresql://fixture:fixture@remote.example/db?sslmode=verify-full&service=other",
		"postgresql://fixture:fixture@remote.example/db?sslmode=verify-full&sslmode=disable",
		"postgresql://fixture@remote.example/db?sslmode=verify-full",
		"postgresql://fixture:fixture@remote.example/?sslmode=verify-full",
		"postgresql://fixture:fixture@remote.example,another.example/db?sslmode=verify-full",
		"postgresql://fixture:fixture@localhost/db?sslmode=disable",
	} {
		if _, err := parsePollingRuntimeDSN(raw); err != errPollingRuntimeUnavailable {
			t.Fatalf("accepted invalid or unverified polling DSN")
		}
	}
	for _, raw := range []string{
		"postgresql://fixture:fixture@127.0.0.1:55492/hookstride_data_plane_test?sslmode=disable",
		"postgresql://fixture:fixture@[::1]:55492/hookstride_data_plane_test?sslmode=disable",
		"postgresql://fixture:fixture@remote.example/db?sslmode=verify-full",
	} {
		cfg, err := parsePollingRuntimeDSN(raw)
		if err != nil || cfg.MaxConns != 4 || len(cfg.ConnConfig.Fallbacks) != 0 {
			t.Fatalf("valid isolated connection configuration rejected: %v", err)
		}
	}
}

func TestCommissionedPollingProfilePinsCanonicalListener(t *testing.T) {
	const target = "11111111-1111-4111-8111-111111111111"
	const prod = "postgres://hookstride_go_polling_runtime:fixture@db.example.test/hookstride?sslmode=verify-full"
	writer, err := pgxpool.ParseConfig("postgres://ordinary:fixture@db.example.test/hookstride?sslmode=verify-full")
	if err != nil {
		t.Fatal(err)
	}
	if cfg, err := commissionedPollingLeaseConfig(prod, "serve-public-ingress", target, writer, true, false); err != nil || cfg == nil {
		t.Fatalf("canonical production profile unavailable: %v", err)
	}
	for _, tc := range []struct {
		dsn, command, target string
		fleet, idle          bool
	}{
		{prod, "serve", target, true, false},
		{prod, "staging-serve-public-ingress", target, true, false},
		{prod, "serve-public-ingress", target, false, false},
		{prod, "serve-public-ingress", target, true, true},
		{prod, "serve-public-ingress", "00000000-0000-0000-0000-000000000000", true, false},
		{"postgres://ordinary:fixture@db.example.test/hookstride?sslmode=verify-full", "serve-public-ingress", target, true, false},
		{"postgres://hookstride_go_polling_runtime:fixture@other.example.test/hookstride?sslmode=verify-full", "serve-public-ingress", target, true, false},
		{"postgres://hookstride_go_polling_runtime:fixture@127.0.0.1/hookstride?sslmode=disable", "serve-public-ingress", target, true, false},
	} {
		if _, err := commissionedPollingLeaseConfig(tc.dsn, tc.command, tc.target, writer, tc.fleet, tc.idle); err != errPollingRuntimeUnavailable {
			t.Fatalf("invalid production profile failed open: %s %v", tc.command, err)
		}
	}
	stage, err := pgxpool.ParseConfig("postgres://ordinary:fixture@127.0.0.1/hookstride_go_staging?sslmode=disable")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := commissionedPollingLeaseConfig(
		"postgres://hookstride_go_polling_runtime:fixture@127.0.0.1/hookstride_go_staging?sslmode=disable",
		"staging-serve-public-ingress", target, stage, true, false,
	); err != nil {
		t.Fatalf("staging compatibility changed: %v", err)
	}
}
