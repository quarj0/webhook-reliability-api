package main

import (
	"context"
	"crypto/sha256"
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

func TestPollingTrustedProjectionAuthority(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	exec := func(statement string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, statement, args...); err != nil {
			t.Fatal(err)
		}
	}
	// Use the actual authority contract in the disposable fixture. The
	// application schema still does not install the staging projection.
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	exec(retentionSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := pool.Exec(end, `
            DROP FUNCTION hookstride_data.prune_commissioned_history(uuid);
            DROP TRIGGER recovery_notice_sequences_delivery_login ON hookstride_data.recovery_notice_sequences;
            DROP TRIGGER recovery_notices_delivery_login ON hookstride_data.recovery_notices;
            DROP TRIGGER circuits_delivery_login ON hookstride_data.destination_circuits;
            DROP TRIGGER dispatch_limits_delivery_login ON hookstride_data.destination_dispatch_limits;
            DROP TRIGGER permits_delivery_login ON hookstride_data.destination_permits;
            DROP TRIGGER destination_publisher_login ON hookstride_data.destination_delivery;
            DROP TRIGGER event_delivery_login ON hookstride_data.events;
            DROP TRIGGER attempt_delivery_login ON hookstride_data.delivery_attempts;
            DROP TRIGGER outbox_delivery_claim_login ON hookstride_data.delivery_outbox;
            DROP TRIGGER projects_delivery_authority_guard ON hookstride_data.projects;
            DROP FUNCTION hookstride_data.check_delivery_claim_login();
            DROP FUNCTION hookstride_data.check_delivery_authority_change();
            DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid,name,name,bigint);
            DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(uuid,name,name,uuid,uuid,bigint,uuid);
            DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(uuid,name,name,bigint,uuid,uuid,bigint,uuid);
            DROP TABLE hookstride_data.compatible_delivery_logins;
            ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope,
                DROP COLUMN delivery_authority_allocation_id,DROP COLUMN delivery_authority_grant_epoch,
                DROP COLUMN delivery_authority_handoff_epoch,DROP COLUMN delivery_authority_epoch,
                DROP COLUMN delivery_publisher_login,DROP COLUMN delivery_authority_login;
        `, pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Error(err)
		}
	})
	for _, filename := range []string{"polling_control_authority.sql", "polling_runtime_authority.sql", "polling_role_readiness.sql", "polling_leases.sql", "polling_projection.sql"} {
		raw, err := os.ReadFile(filename)
		if err != nil {
			t.Fatal(err)
		}
		exec(string(raw), pgx.QueryExecModeSimpleProtocol)
	}
	tenant, foreign := seedTenant(t, ctx, pool, 10), seedTenant(t, ctx, pool, 10)
	var targetID, workspace, allocation, handoff, dest string
	if err := pool.QueryRow(ctx, `SELECT id::text,gen_random_uuid()::text,gen_random_uuid()::text,
        gen_random_uuid()::text,gen_random_uuid()::text FROM hookstride_data.workspace_escrow_authority WHERE singleton`).Scan(&targetID, &workspace, &allocation, &handoff, &dest); err != nil {
		t.Fatal(err)
	}
	// Drop the old fence on this fixture only; the checked-in live schema
	// remains HTTP-only until all runtime gates pass.
	exec("ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only")
	exec("ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_transport_valid CHECK (transport IN ('http','polling'))")
	t.Cleanup(func() {
		for _, stmt := range []string{
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1",
			"DELETE FROM hookstride_data.events WHERE project_id=$1 AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling')",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling'",
			"DELETE FROM hookstride_data.workspace_intake_grant_projects WHERE project_id=$1",
			"DELETE FROM hookstride_data.workspace_intake_projects WHERE project_id=$1",
		} {
			if _, err := pool.Exec(ctx, stmt, tenant.project); err != nil {
				t.Error(err)
			}
		}
		if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1", workspace); err != nil {
			t.Error(err)
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_transport_valid, ADD CONSTRAINT go_destination_http_transport_only CHECK (transport='http')"); err != nil {
			t.Error(err)
		}
	})
	createRole := func(role string, functions []string) *pgxpool.Pool {
		t.Helper()
		quoted := pgx.Identifier{role}.Sanitize()
		exec("CREATE ROLE " + quoted + " LOGIN PASSWORD 'polling-projection-fixture-local-only' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
		t.Cleanup(func() {
			end, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			defer cancel()
			if _, err := pool.Exec(end, "DELETE FROM hookstride_data.polling_runtime_receipts WHERE login_oid=to_regrole($1)::oid", role); err != nil {
				t.Error(err)
			}
			if _, err := pool.Exec(end, "DROP OWNED BY "+quoted+"; DROP ROLE "+quoted, pgx.QueryExecModeSimpleProtocol); err != nil {
				t.Error(err)
			}
		})
		exec("GRANT USAGE ON SCHEMA hookstride_data TO " + quoted)
		for _, fn := range functions {
			exec("GRANT EXECUTE ON FUNCTION hookstride_data." + fn + " TO " + quoted)
		}
		conf, err := pgxpool.ParseConfig(os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
		if err != nil {
			t.Fatal(err)
		}
		conf.ConnConfig.User = role
		conf.ConnConfig.Password = "polling-projection-fixture-local-only"
		connection, err := pgxpool.NewWithConfig(ctx, conf)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(connection.Close)
		return connection
	}
	publisherName := "polling_project_publisher_" + strings.ReplaceAll(tenant.project, "-", "")[:16]
	publisher := createRole(publisherName, []string{"publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb)"})
	workerName := "polling_project_worker_" + strings.ReplaceAll(tenant.project, "-", "")[:16]
	worker := createRole(workerName, []string{"prune_commissioned_history(uuid)"})
	runtime := createRole("hookstride_go_polling_runtime", []string{
		"polling_lease_runtime_ready(uuid)", "poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)", "poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)",
	})
	control := createRole("polling_project_control_"+strings.ReplaceAll(tenant.project, "-", "")[:16], []string{
		"polling_control_ready(uuid)", "polling_project_capability(uuid,uuid,uuid,uuid)", "polling_control_inventory(uuid,uuid)",
		"polling_control_create_group(uuid,uuid,text,integer)", "polling_control_delete_group(uuid,uuid,uuid,text)",
		"polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
		"polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
		"polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)", "polling_control_revoke(uuid,uuid,uuid,uuid)",
	})
	capability := func(target, account, project, epoch string, want int) {
		t.Helper()
		var actual int
		err := control.QueryRow(ctx, "SELECT hookstride_data.polling_project_capability($1,$2,$3,$4)", target, account, project, epoch).Scan(&actual)
		if err != nil || actual != want {
			t.Fatalf("capability=%d want=%d err=%v", actual, want, err)
		}
	}
	exec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
        VALUES($1,date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date,50,clock_timestamp()+interval '1 hour',$2,1)`, workspace, allocation)
	exec("INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1,$2)", tenant.project, workspace)
	exec("INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) VALUES($1,$2)", allocation, tenant.project)
	exec(`UPDATE hookstride_data.projects SET delivery_authority_login=to_regrole($5)::oid,
      delivery_publisher_login=to_regrole($2)::oid,delivery_authority_epoch=1,delivery_authority_allocation_id=$3,
      delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=$4,
      config_generation=1,config_expires_at=clock_timestamp()+interval '5 minutes',monthly_limit=NULL WHERE id=$1`, tenant.project, publisherName, allocation, handoff, workerName)
	const stmt = "SELECT hookstride_data.publish_polling_projection($1,$2,$3,$4,$5,$6,$7,$8,$9)"
	desired := []map[string]string{{"id": dest, "name": "Pull fixture"}}
	encode := func(value any) []byte {
		raw, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	publish := func(limit int, value any, want bool) {
		t.Helper()
		var ready bool
		err := publisher.QueryRow(ctx, stmt, targetID, tenant.project, workspace, handoff, allocation, 1, 1, limit, encode(value)).Scan(&ready)
		if err != nil || ready != want {
			t.Fatalf("publication readiness=%v want=%v err=%v", ready, want, err)
		}
	}
	reject := func(connection *pgxpool.Pool, code string, args ...any) {
		t.Helper()
		var pgErr *pgconn.PgError
		var ready bool
		err := connection.QueryRow(ctx, stmt, args...).Scan(&ready)
		if !errors.As(err, &pgErr) || pgErr.Code != code {
			t.Fatalf("unexpected rejection = %v want=%s", err, code)
		}
	}
	reject(pool, "42501", targetID, tenant.project, workspace, handoff, allocation, 1, 1, 3, encode(desired))
	reject(publisher, "42501", workspace, tenant.project, workspace, handoff, allocation, 1, 1, 3, encode(desired))
	reject(publisher, "42501", targetID, foreign.project, workspace, handoff, allocation, 1, 1, 3, encode(desired))
	reject(publisher, "42501", targetID, tenant.project, foreign.project, handoff, allocation, 1, 1, 3, encode(desired))
	reject(publisher, "42501", targetID, tenant.project, workspace, handoff, allocation, 1, 2, 3, encode(desired))
	publish(3, desired, false)
	capability(targetID, workspace, tenant.project, handoff, 0)
	var count int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.destinations WHERE project_id=$1 AND transport='polling'", tenant.project).Scan(&count); err != nil || count != 0 {
		t.Fatalf("unready projection created destination: %d %v", count, err)
	}
	if !pollingLeaseRuntimeReady(ctx, runtime, targetID) {
		t.Fatal("runtime receipt failed")
	}
	publish(3, []map[string]string{}, true)
	capability(targetID, workspace, tenant.project, handoff, 3)
	capability(workspace, workspace, tenant.project, handoff, 0)
	capability(targetID, foreign.project, tenant.project, handoff, 0)
	capability(targetID, workspace, foreign.project, handoff, 0)
	capability(targetID, workspace, tenant.project, foreign.project, 0)
	reject(publisher, "22023", targetID, tenant.project, workspace, handoff, allocation, 1, 1, 9, encode(desired))
	reject(publisher, "22023", targetID, tenant.project, workspace, handoff, allocation, 1, 1, 3, encode([]map[string]string{{"id": dest, "name": "bad", "url": "https://fixture.invalid"}}))
	reject(publisher, "23514", targetID, tenant.project, workspace, handoff, allocation, 1, 1, 3, encode([]map[string]string{{"id": tenant.endpoints[0], "name": "HTTP conflict"}}))
	publish(3, desired, true)
	var defaultCount int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM hookstride_data.polling_consumers WHERE project_id=$1 AND destination_id=$2 AND name='default'", tenant.project, dest).Scan(&defaultCount); err != nil || defaultCount != 1 {
		t.Fatal("default group must be provisioned exactly once")
	}
	var cap int
	var epoch string
	if err := pool.QueryRow(ctx, `SELECT s.consumer_group_limit,p.polling_admission_epoch::text
      FROM hookstride_data.polling_streams s JOIN hookstride_data.projects p ON p.id=s.project_id
      WHERE s.project_id=$1 AND s.destination_id=$2`, tenant.project, dest).Scan(&cap, &epoch); err != nil || cap != 3 || epoch != handoff {
		t.Fatalf("projection cap=%d epoch=%s err=%v", cap, epoch, err)
	}
	store := postgresStore{pool}
	group, err := store.createPollingConsumer(ctx, tenant.project, dest, "worker")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.createPollingConsumer(ctx, tenant.project, dest, "second"); err != nil {
		t.Fatal(err)
	}
	events, _, err := store.accept(ctx, sha256.Sum256([]byte(tenant.key)), acceptance{Deliveries: []delivery{{dest, "poll.project.fixture", json.RawMessage(`{"n":1}`)}}})
	if err != nil || len(events) != 1 {
		t.Fatalf("projected polling intake: %v", err)
	}
	digest := sha256.Sum256([]byte(tenant.key))
	detail, err := store.lookup(ctx, digest, events[0].ID)
	if err != nil || !strings.Contains(string(detail), `"transport": "polling"`) || !strings.Contains(string(detail), `"state": "queued"`) {
		t.Fatalf("polling history=%s err=%v", detail, err)
	}
	page, err := store.list(ctx, digest, eventListOptions{limit: 25})
	if err != nil || page.Count != 1 || !strings.Contains(string(page.Results), `"state": "queued"`) {
		t.Fatalf("polling list=%s err=%v", page.Results, err)
	}
	if _, err := store.lookup(ctx, sha256.Sum256([]byte(foreign.key)), events[0].ID); !errors.Is(err, errNotFound) {
		t.Fatalf("foreign history: %v", err)
	}
	grant, err := store.issuePollingCredential(ctx, issuePollingCredentialParams{ProjectID: tenant.project, DestinationID: dest, ConsumerID: group, AllowRead: true, AllowAck: true, ExpiresAt: time.Now().Add(time.Hour)})
	if err != nil {
		t.Fatal(err)
	}
	pollScope := pollingTarget{tenant.project, dest, group}
	leasedStore := pollingLeaseRuntimeStore{runtime}
	lease, err := leasedStore.claimPollingLease(ctx, grant.Digest, pollScope, 1)
	if err != nil || len(lease) != 1 {
		t.Fatalf("claim: %+v %v", lease, err)
	}
	if _, err := leasedStore.acknowledgePollingLease(ctx, grant.Digest, pollScope, lease[0].LeaseID, 1); err != nil {
		t.Fatal(err)
	}
	detail, err = store.lookup(ctx, digest, events[0].ID)
	if err != nil || !strings.Contains(string(detail), `"state": "polled"`) || !strings.Contains(string(detail), `"acknowledged_groups": 1`) {
		t.Fatalf("polling acknowledgement history=%s err=%v", detail, err)
	}
	stats, err := store.stats(ctx, digest)
	if err != nil || stats.Events.Total != 1 || stats.Events.Polling != 1 || stats.Events.Pending != 0 || stats.Events.Delivered != 0 {
		t.Fatalf("polling stats=%+v err=%v", stats, err)
	}
	metrics, err := store.projectDeliveryMetrics(ctx, tenant.project, 1)
	if err != nil || metrics.Events.Total != 0 || metrics.Queue.Pending != 0 {
		t.Fatalf("HTTP metrics include poll: %+v err=%v", metrics, err)
	}
	publish(1, desired, true)
	if err := pool.QueryRow(ctx, "SELECT consumer_group_limit FROM hookstride_data.polling_streams WHERE project_id=$1 AND destination_id=$2", tenant.project, dest).Scan(&cap); err != nil || cap != 1 {
		t.Fatal("downgrade not projected")
	}
	publish(1, []map[string]string{}, true)
	var pullActive, httpActive, anyPollingAdmission bool
	if err := pool.QueryRow(ctx, `SELECT
      (SELECT active FROM hookstride_data.destinations WHERE project_id=$1 AND id=$2),
      (SELECT active FROM hookstride_data.destinations WHERE project_id=$1 AND id=$3),
      (SELECT polling_admission_epoch IS NOT NULL FROM hookstride_data.projects WHERE id=$1)`, tenant.project, dest, tenant.endpoints[0]).Scan(&pullActive, &httpActive, &anyPollingAdmission); err != nil || pullActive || !httpActive || anyPollingAdmission {
		t.Fatalf("omission affected wrong transport: %t %t %v", pullActive, httpActive, err)
	}
	var items, groups int
	if err := pool.QueryRow(ctx, `SELECT
      (SELECT count(*) FROM hookstride_data.polling_items WHERE project_id=$1 AND destination_id=$2),
      (SELECT count(*) FROM hookstride_data.polling_consumers WHERE project_id=$1 AND destination_id=$2 AND id=$3)`, tenant.project, dest, group).Scan(&items, &groups); err != nil || items != 1 || groups != 1 {
		t.Fatal("omission lost stream history")
	}
	publish(1, desired, true)
	exec("UPDATE hookstride_data.polling_runtime_receipts SET expires_at=clock_timestamp()-interval '1 second' WHERE target_id=$1", targetID)
	publish(1, desired, false)
	capability(targetID, workspace, tenant.project, handoff, 0)
	var commissioned bool
	if err := pool.QueryRow(ctx, "SELECT polling_admission_epoch IS NOT NULL FROM hookstride_data.projects WHERE id=$1", tenant.project).Scan(&commissioned); err != nil || commissioned {
		t.Fatal("expired receipt left polling commissioned")
	}
	// The ordinary commissioned worker retention path must expire pull
	// payloads while preserving consumer offsets and the retained floor.
	exec("UPDATE hookstride_data.events SET created_at=clock_timestamp()-interval '100 days' WHERE project_id=$1 AND destination_id=$2", tenant.project, dest)
	tx, err := worker.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, "SET LOCAL hookstride.delivery_epoch='1'"); err != nil {
		t.Fatal(err)
	}
	var pruned, compact int64
	if err := tx.QueryRow(ctx, "SELECT events_deleted,receipts_deleted FROM hookstride_data.prune_commissioned_history($1)", tenant.project).Scan(&pruned, &compact); err != nil || pruned != 1 {
		t.Fatalf("polling retention=%d err=%v", pruned, err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	var floor, acknowledged int64
	if err := pool.QueryRow(ctx, `SELECT s.retained_from,c.acknowledged_position FROM hookstride_data.polling_streams s
        JOIN hookstride_data.polling_consumers c ON (c.project_id,c.destination_id)=(s.project_id,s.destination_id)
        WHERE s.project_id=$1 AND s.destination_id=$2 AND c.id=$3`, tenant.project, dest, group).Scan(&floor, &acknowledged); err != nil || floor != 2 || acknowledged != 1 {
		t.Fatalf("retention floor=%d ack=%d err=%v", floor, acknowledged, err)
	}
	// On re-commissioning a lagging consumer cannot silently skip past
	// expired retained payloads; an explicit retention gap is returned.
	if !pollingLeaseRuntimeReady(ctx, runtime, targetID) {
		t.Fatal("lease readiness failed")
	}
	publish(1, desired, true)
	var lagging string
	if err := pool.QueryRow(ctx, "SELECT id::text FROM hookstride_data.polling_consumers WHERE project_id=$1 AND destination_id=$2 AND name='default'", tenant.project, dest).Scan(&lagging); err != nil {
		t.Fatal(err)
	}
	laggingKey, err := store.issuePollingCredential(ctx, issuePollingCredentialParams{ProjectID: tenant.project, DestinationID: dest, ConsumerID: lagging, AllowRead: true, AllowAck: true, ExpiresAt: time.Now().Add(time.Hour)})
	if err != nil {
		t.Fatal(err)
	}
	var pgErr *pgconn.PgError
	if _, err := leasedStore.claimPollingLease(ctx, laggingKey.Digest, pollingTarget{tenant.project, dest, lagging}, 1); !errors.As(err, &pgErr) || pgErr.Code != "HSP01" {
		t.Fatalf("retention gap: %v", err)
	}
}
