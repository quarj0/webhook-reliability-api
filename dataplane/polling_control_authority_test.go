package main

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestPollingControlAuthorityLeastPrivilege(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 5)
	other := seedTenant(t, ctx, pool, 5)
	schema, err := os.ReadFile("polling_control_authority.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, string(schema), pgx.QueryExecModeSimpleProtocol); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		for _, stmt := range []string{
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling'",
		} {
			if _, err := pool.Exec(ctx, stmt, owner.project); err != nil {
				t.Errorf("cleanup: %v", err)
			}
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK (transport='http')"); err != nil {
			t.Errorf("restore fence: %v", err)
		}
	})
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.projects SET config_expires_at=clock_timestamp()+interval '5 minutes',polling_admission_epoch=gen_random_uuid() WHERE id=$1`, owner.project); err != nil {
		t.Fatal(err)
	}
	var dest string
	if err := pool.QueryRow(ctx, `INSERT INTO hookstride_data.destinations(project_id,id,transport)
        VALUES($1,gen_random_uuid(),'polling') RETURNING id::text`, owner.project).Scan(&dest); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.sync_polling_stream($1,$2,3)`, owner.project, dest); err != nil {
		t.Fatal(err)
	}
	role := "polling_control_fixture_" + strings.ReplaceAll(owner.project, "-", "")[:16]
	roleSQL := pgx.Identifier{role}.Sanitize()
	if _, err := pool.Exec(ctx, "CREATE ROLE "+roleSQL+" LOGIN PASSWORD 'polling-fixture-local-only' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"); err != nil {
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
	for _, signature := range []string{
		"polling_control_inventory(uuid,uuid)",
		"polling_control_create_group(uuid,uuid,text,integer)",
		"polling_control_delete_group(uuid,uuid,uuid,text)",
		"polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
		"polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
		"polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)",
		"polling_control_revoke(uuid,uuid,uuid,uuid)",
	} {
		if _, err := pool.Exec(ctx, "GRANT EXECUTE ON FUNCTION hookstride_data."+signature+" TO "+roleSQL); err != nil {
			t.Fatal(err)
		}
	}
	conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
	if err != nil {
		t.Fatal(err)
	}
	// The disposable loopback fixture allows authenticating a fresh test role,
	// without granting real credentials or using a customer database.
	conf.ConnConfig.User = role
	conf.ConnConfig.Password = "polling-fixture-local-only"
	restricted, err := pgxpool.NewWithConfig(ctx, conf)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(restricted.Close)
	// SET ROLE would retain session_user as the privileged owner and is not
	// equivalent to a separate login. Use real role connection above.
	reject := func(query, code string, args ...any) {
		t.Helper()
		_, err := restricted.Exec(ctx, query, args...)
		var pgErr *pgconn.PgError
		if !errors.As(err, &pgErr) || pgErr.Code != code {
			t.Fatalf("expected %s, got %v", code, err)
		}
	}
	reject("SELECT * FROM hookstride_data.events", "42501")
	reject("SELECT * FROM hookstride_data.polling_credentials", "42501")
	reject("SELECT hookstride_data.create_polling_consumer($1,$2,'unsafe')", "42501", owner.project, dest)
	reject("SELECT hookstride_data.sync_polling_stream($1,$2,10)", "42501", owner.project, dest)
	reject("SELECT hookstride_data.polling_control_inventory($1,$2)", "P0002", other.project, dest)
	var pgErr *pgconn.PgError
	if _, err := pool.Exec(ctx, `SELECT hookstride_data.polling_control_inventory($1,$2)`, owner.project, dest); !errors.As(err, &pgErr) || pgErr.Code != "42501" {
		t.Fatalf("privileged role unexpectedly usable: %v", err)
	}
	var consumer string
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_create_group($1,$2,'billing',1)::text`, owner.project, dest).Scan(&consumer); err != nil {
		t.Fatal(err)
	}
	reject("SELECT hookstride_data.polling_control_create_group($1,$2,'extra',1)", "HSP04", owner.project, dest)
	// The current plan can permit more groups only up to its independently
	// published allocation. No customer-supplied group-limit projection.
	var second string
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_create_group($1,$2,'alerts',3)::text`, owner.project, dest).Scan(&second); err != nil {
		t.Fatal(err)
	}
	grant, err := generatePollingToken()
	if err != nil {
		t.Fatal(err)
	}
	expire := time.Now().Add(time.Hour)
	var handle string
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_issue($1,$2,$3,$4,$5,true,false,$6)::text`, owner.project, dest, consumer, grant.Digest[:], grant.Prefix, expire).Scan(&handle); err != nil {
		t.Fatal(err)
	}
	reject("SELECT hookstride_data.polling_control_list_credentials($1,$2,$3,$4,50)", "P0002", owner.project, dest, second, handle)
	var raw []byte
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_list_credentials($1,$2,$3,NULL,50)`, owner.project, dest, consumer).Scan(&raw); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), grant.Token) || strings.Contains(string(raw), "digest") || !strings.Contains(string(raw), handle) {
		t.Fatal("unexpected credential inventory")
	}
	next, err := generatePollingToken()
	if err != nil {
		t.Fatal(err)
	}
	reject("SELECT hookstride_data.polling_control_rotate($1,$2,$3,$4,$5,$6,$7)", "P0002", owner.project, dest, second, handle, next.Digest[:], next.Prefix, expire)
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_rotate($1,$2,$3,$4,$5,$6,$7)`, owner.project, dest, consumer, handle, next.Digest[:], next.Prefix, expire).Scan(&raw); err != nil {
		t.Fatal(err)
	}
	var rotated struct {
		ID   string `json:"id"`
		Read bool   `json:"allow_read"`
		Ack  bool   `json:"allow_ack"`
	}
	if err := json.Unmarshal(raw, &rotated); err != nil || rotated.ID == handle || !rotated.Read || rotated.Ack {
		t.Fatalf("rotation escalated grant or failed: %+v %v", rotated, err)
	}
	store := postgresStore{pool}
	target := pollingTarget{owner.project, dest, consumer}
	if _, err := store.poll(ctx, grant.Digest, target, 1); !errors.As(err, &pgErr) || pgErr.Code != "HSP03" {
		t.Fatalf("old credential still active: %v", err)
	}
	if _, err := store.poll(ctx, next.Digest, target, 1); err != nil {
		t.Fatal(err)
	}
	if _, err := store.acknowledgePoll(ctx, next.Digest, target, 0); !errors.As(err, &pgErr) || pgErr.Code != "HSP03" {
		t.Fatalf("read-only rotation escalated ack: %v", err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1 AND id=$2", owner.project, dest); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET polling_admission_epoch=NULL WHERE id=$1", owner.project); err != nil {
		t.Fatal(err)
	}
	reject("SELECT hookstride_data.polling_control_create_group($1,$2,'paused',10)", "P0002", owner.project, dest)
	var revoked bool
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_revoke($1,$2,$3,$4)`, owner.project, dest, second, rotated.ID).Scan(&revoked); err != nil || revoked {
		t.Fatalf("cross-group revoke: %v %v", revoked, err)
	}
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_revoke($1,$2,$3,$4)`, owner.project, dest, consumer, rotated.ID).Scan(&revoked); err != nil || !revoked {
		t.Fatalf("revoke: %v %v", revoked, err)
	}
	var removed bool
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_delete_group($1,$2,$3,'wrong')`, owner.project, dest, consumer).Scan(&removed); err != nil || removed {
		t.Fatalf("unconfirmed delete: %v %v", removed, err)
	}
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_delete_group($1,$2,$3,'billing')`, owner.project, dest, consumer).Scan(&removed); err != nil || !removed {
		t.Fatalf("delete group: %v %v", removed, err)
	}
	if err := restricted.QueryRow(ctx, `SELECT hookstride_data.polling_control_inventory($1,$2)`, owner.project, dest).Scan(&raw); err != nil || strings.Contains(string(raw), consumer) {
		t.Fatalf("group inventory: %s %v", raw, err)
	}
}
