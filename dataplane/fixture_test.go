package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"io"
	"net/http"
	"os"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"
)

type testTenant struct {
	project   string
	key       string
	endpoints []string
}

func TestDataPlaneServerProcess(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_TEST_CHILD") != "1" {
		return
	}
	os.Args = []string{os.Args[0], "serve"}
	main()
	os.Exit(0)
}

func seedTenant(t *testing.T, ctx context.Context, pool *pgxpool.Pool, limit int) testTenant {
	t.Helper()
	var tenant testTenant
	if err := pool.QueryRow(ctx, `
		INSERT INTO hookstride_data.projects (id, monthly_limit) VALUES (gen_random_uuid(),$1)
		RETURNING id::text`, limit).Scan(&tenant.project); err != nil {
		t.Fatal(err)
	}
	tenant.key = "whrk_fixture_" + tenant.project
	digest := sha256.Sum256([]byte(tenant.key))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.api_keys (digest,project_id) VALUES ($1,$2::uuid)", digest[:], tenant.project); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		var id string
		if err := pool.QueryRow(ctx, `
			INSERT INTO hookstride_data.destinations (project_id,id) VALUES ($1::uuid,gen_random_uuid())
			RETURNING id::text`, tenant.project).Scan(&id); err != nil {
			t.Fatal(err)
		}
		tenant.endpoints = append(tenant.endpoints, id)
	}
	return tenant
}

func call(client *http.Client, base, method, path, key, idem string, body []byte) (int, []byte, error) {
	req, err := http.NewRequest(method, base+path, bytes.NewReader(body))
	if err != nil {
		return 0, nil, err
	}
	req.Header.Set("Authorization", "Bearer "+key)
	if method == "POST" {
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Idempotency-Key", idem)
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 16384))
	return resp.StatusCode, raw, err
}
