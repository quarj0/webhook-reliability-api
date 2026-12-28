package main

import "testing"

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
