package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestPollingRuntimeExecuteOnly(t *testing.T) {
	t.Run("distinct_role_readiness", TestPollingRoleReadinessDistinctGrants)
	t.Run("trusted_projection_authority", TestPollingTrustedProjectionAuthority)
	t.Run("leased_concurrent_workers", TestPollingLeasedConcurrentWorkers)
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 5)
	foreign := seedTenant(t, ctx, pool, 5)
	for _, file := range []string{"polling_runtime_authority.sql", "polling_role_readiness.sql"} {
		sql, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := pool.Exec(ctx, string(sql), pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Fatal(err)
		}
	}
	var fleetTarget string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.workspace_escrow_authority WHERE singleton").Scan(&fleetTarget); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		for _, stmt := range []string{
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.events WHERE project_id=$1::uuid AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling')",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling'",
		} {
			if _, err := pool.Exec(ctx, stmt, tenant.project); err != nil {
				t.Errorf("cleanup: %v", err)
			}
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK (transport='http')"); err != nil {
			t.Errorf("restore fence: %v", err)
		}
	})
	provision := func() {
		t.Helper()
		if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET polling_admission_epoch=gen_random_uuid(),
			config_expires_at=clock_timestamp()+interval '5 minutes' WHERE id=$1`, tenant.project); err != nil {
			t.Fatal(err)
		}
	}
	provision()
	var dest string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.destinations(project_id,id,transport)
		 VALUES($1,gen_random_uuid(),'polling') RETURNING id::text`, tenant.project).Scan(&dest); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "SELECT hookstride_data.sync_polling_stream($1,$2,3)", tenant.project, dest); err != nil {
		t.Fatal(err)
	}
	owner := postgresStore{pool}
	consumer, err := owner.createPollingConsumer(ctx, tenant.project, dest, "runtime")
	if err != nil {
		t.Fatal(err)
	}
	otherConsumer, err := owner.createPollingConsumer(ctx, tenant.project, dest, "unrelated")
	if err != nil {
		t.Fatal(err)
	}
	issue := func(ack bool) issuedPollingCredential {
		t.Helper()
		grant, err := owner.issuePollingCredential(ctx, issuePollingCredentialParams{
			ProjectID: tenant.project, DestinationID: dest, ConsumerID: consumer,
			AllowRead: true, AllowAck: ack, ExpiresAt: time.Now().Add(time.Hour),
		})
		if err != nil {
			t.Fatal(err)
		}
		return grant
	}
	readOnly := issue(false)
	readAck := issue(true)
	if events, _, err := owner.accept(ctx, sha256.Sum256([]byte(tenant.key)), acceptance{
		Deliveries: []delivery{{dest, "poll.runtime.fixture", json.RawMessage(`{"sequence":1}`)}},
	}); err != nil || len(events) != 1 {
		t.Fatalf("intake: %v", err)
	}
	role := "polling_runtime_fixture_" + strings.ReplaceAll(tenant.project, "-", "")[:16]
	roleSQL := pgx.Identifier{role}.Sanitize()
	if _, err := pool.Exec(ctx, "CREATE ROLE "+roleSQL+" LOGIN PASSWORD 'polling-runtime-local-fixture' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		cleanCtx, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		if _, err := pool.Exec(cleanCtx, "DROP OWNED BY "+roleSQL+"; DROP ROLE "+roleSQL, pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Errorf("role cleanup: %v", err)
		}
	})
	if _, err := pool.Exec(ctx, "GRANT USAGE ON SCHEMA hookstride_data TO "+roleSQL); err != nil {
		t.Fatal(err)
	}
	for _, sig := range []string{"polling_runtime_ready(uuid)", "poll_runtime_batch(bytea,uuid,uuid,uuid,integer,integer)", "poll_runtime_ack(bytea,uuid,uuid,uuid,bigint)"} {
		if _, err := pool.Exec(ctx, "GRANT EXECUTE ON FUNCTION hookstride_data."+sig+" TO "+roleSQL); err != nil {
			t.Fatal(err)
		}
	}
	conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	conf.ConnConfig.User = role
	conf.ConnConfig.Password = "polling-runtime-local-fixture"
	restricted, err := pgxpool.NewWithConfig(ctx, conf)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(restricted.Close)
	for _, query := range []string{"SELECT * FROM hookstride_data.events", "SELECT * FROM hookstride_data.polling_credentials",
		"SELECT hookstride_data.create_polling_consumer(NULL,NULL,'blocked')"} {
		var pgErr *pgconn.PgError
		if _, err := restricted.Exec(ctx, query); !errors.As(err, &pgErr) || pgErr.Code != "42501" {
			t.Fatalf("unexpected authority: %s: %v", query, err)
		}
	}
	endpoint := &pollingEndpoint{store: pollingRuntimeStore{restricted}, check: func(ctx context.Context) bool { return pollingRuntimeReady(ctx, restricted, fleetTarget) }}
	handler := (api{publicV2API: true, polling: endpoint}).routes()
	health := httptest.NewRecorder()
	handler.ServeHTTP(health, httptest.NewRequest(http.MethodGet, "/api/v2/health/", nil))
	if health.Code != http.StatusOK || health.Header().Get("X-Hookstride-Polling-Stream") != "whpc-v1" {
		t.Fatal("authorized polling capability missing")
	}

	request := func(project, destination, group, op, token, body string, want int) string {
		t.Helper()
		req := httptest.NewRequest(http.MethodPost, "/api/v2/polling/"+project+"/"+destination+"/"+group+"/"+op+"/", strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+token)
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != want || rec.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("%s=%d want=%d: %s", op, rec.Code, want, rec.Body.String())
		}
		return rec.Body.String()
	}
	request(foreign.project, dest, consumer, "poll", readAck.Token, "{}", 401)
	request(tenant.project, dest, otherConsumer, "poll", readAck.Token, "{}", 401)
	request(tenant.project, dest, consumer, "poll", tenant.key, "{}", 401)
	if body := request(tenant.project, dest, consumer, "poll", readOnly.Token, "{}", 200); !strings.Contains(body, "poll.runtime.fixture") || !strings.Contains(body, `"position":"1"`) || !strings.Contains(body, `"sequence":1`) {
		t.Fatalf("event mismatch: %s", body)
	}
	request(tenant.project, dest, consumer, "ack", readOnly.Token, `{"position":"1"}`, 401)
	request(tenant.project, dest, consumer, "ack", readAck.Token, `{"position":"2"}`, 409)
	request(tenant.project, dest, consumer, "ack", readAck.Token, `{"position":"1"}`, 200)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET polling_admission_epoch=NULL WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	request(tenant.project, dest, consumer, "poll", readAck.Token, "{}", 401)
	provision()
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at=NULL WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	request(tenant.project, dest, consumer, "poll", readAck.Token, "{}", 401)
	provision()
	target := pollingTarget{tenant.project, dest, consumer}
	var pgErr *pgconn.PgError
	if _, err := (pollingRuntimeStore{pool}).poll(ctx, readAck.Digest, target, 1); !errors.As(err, &pgErr) || pgErr.Code != "42501" {
		t.Fatalf("privileged pool accepted: %v", err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.polling_credentials SET revoked_at=clock_timestamp() WHERE digest=$1", readAck.Digest[:]); err != nil {
		t.Fatal(err)
	}
	request(tenant.project, dest, consumer, "poll", readAck.Token, "{}", 401)
}
