package main

import (
	"context"
	_ "embed"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

//go:embed experimental/scheduled_replay_reservation.sql
var scheduledReservationSQL string

//go:embed experimental/scheduled_replay_due.sql
var scheduledDueSQL string

//go:embed experimental/scheduled_replay_publication.sql
var scheduledPublicationSQL string

//go:embed experimental/lease_replay_recovery.sql
var leaseReplayRecoverySQL string

//go:embed experimental/lease_replay_publication.sql
var leaseReplayPublicationSQL string

func TestScheduledReservationRestrictedWorker(t *testing.T) {
	ctx, admin := deliveryTestDatabase(t)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := admin.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec(deliveryClaimAuthorityDraftSQL, pgx.QueryExecModeSimpleProtocol)
	exec(retentionSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_, err := admin.Exec(end, `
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
			DROP FUNCTION hookstride_data.commission_delivery_claim_login(uuid, name, name, bigint);
			DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(uuid, name, name, uuid, uuid, bigint, uuid);
			DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(uuid, name, name, bigint, uuid, uuid, bigint, uuid);
			DROP TABLE hookstride_data.compatible_delivery_logins;
			ALTER TABLE hookstride_data.projects DROP CONSTRAINT projects_delivery_authority_scope,
			    DROP COLUMN delivery_authority_allocation_id, DROP COLUMN delivery_authority_grant_epoch,
			    DROP COLUMN delivery_authority_handoff_epoch;
			ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_epoch, DROP COLUMN delivery_publisher_login;
			ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_login;`,
			pgx.QueryExecModeSimpleProtocol)
		if err != nil {
			t.Error(err)
		}
	})

	exec(scheduledReservationSQL, pgx.QueryExecModeSimpleProtocol)
	exec(scheduledDueSQL, pgx.QueryExecModeSimpleProtocol)
	exec(scheduledPublicationSQL, pgx.QueryExecModeSimpleProtocol)
	exec(leaseReplayRecoverySQL, pgx.QueryExecModeSimpleProtocol)
	exec(leaseReplayPublicationSQL, pgx.QueryExecModeSimpleProtocol)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if _, err := admin.Exec(end, `DROP FUNCTION hookstride_data.publish_recovery_replay(uuid,bigint,jsonb);
			DROP FUNCTION hookstride_data.advance_lease_replay(uuid,uuid,integer);
			DROP TABLE hookstride_data.recovery_replay_projection;
			DROP FUNCTION hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb);
			DROP FUNCTION hookstride_data.due_scheduled_replay_destinations(uuid,integer);
			DROP FUNCTION hookstride_data.reserve_scheduled_replay(uuid,uuid);
			DROP FUNCTION hookstride_data.replay_grant_valid(uuid);
			DROP TABLE hookstride_data.scheduled_replay_projection`, pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Error(err)
		}
	})
	tenant := seedTenant(t, ctx, admin, 10)
	foreign := seedTenant(t, ctx, admin, 10)
	event := seedDelivery(t, ctx, postgresStore{admin}, tenant)
	// An older metered original whose initial receiver 503 was followed by
	// a permanent 400 must not head-of-line block the next eligible original.
	blocker := seedDelivery(t, ctx, postgresStore{admin}, tenant)
	dest := tenant.endpoints[0]
	workerName := "scheduled_reservation_worker_fixture"
	publisherName := "scheduled_replay_publisher_fixture"
	publisher := claimFixtureRole(t, ctx, admin, publisherName, true)
	login := claimFixtureRole(t, ctx, admin, workerName, false)
	pinned := newRuntimePool(ctx, login.Config(), 2, "1")
	t.Cleanup(pinned.Close)
	var workspace, allocation, handoff string
	if err := admin.QueryRow(ctx, "SELECT gen_random_uuid()::text,gen_random_uuid()::text,gen_random_uuid()::text").Scan(&workspace, &allocation, &handoff); err != nil {
		t.Fatal(err)
	}
	exec(`INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES ($1,$2)`, tenant.project, workspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grants
		(workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
		VALUES ($1,date_trunc('month',CURRENT_DATE)::date,10,2,clock_timestamp()+interval '1 hour',$2,1)`, workspace, allocation)
	exec(`INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id) VALUES ($1,$2)`, allocation, tenant.project)
	t.Cleanup(func() {
		end, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		for _, query := range []string{
			"DELETE FROM hookstride_data.workspace_intake_grant_projects WHERE allocation_id=$1::uuid",
			"DELETE FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1::uuid",
		} {
			if _, err := admin.Exec(end, query, allocation); err != nil {
				t.Error(err)
			}
		}
		if _, err := admin.Exec(end, "DELETE FROM hookstride_data.workspace_intake_projects WHERE project_id=$1", tenant.project); err != nil {
			t.Error(err)
		}
	})
	exec(`UPDATE hookstride_data.projects SET delivery_authority_login=$2::regrole::oid,
		delivery_authority_epoch=1, delivery_publisher_login=$3::regrole::oid, config_expires_at=clock_timestamp()+interval '1 hour',
		delivery_authority_allocation_id=$4,delivery_authority_grant_epoch=1,delivery_authority_handoff_epoch=$5
		WHERE id=$1`, tenant.project, workerName, publisherName, allocation, handoff)
	exec(`INSERT INTO hookstride_data.destination_delivery
		(project_id,destination_id,config,auto_replay_policy,auto_replay_config_digest,auto_replay_activated_at,expires_at)
		SELECT $1::uuid,$2::uuid,decode('aa','hex'),decode(repeat('11',32),'hex'),
		sha256(decode('aa','hex')),created_at-interval '1 second',clock_timestamp()+interval '1 hour'
		FROM hookstride_data.events WHERE id=$3`, tenant.project, dest, event)
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb) TO " + pgx.Identifier{publisherName}.Sanitize())
	var generation int64
	if err := admin.QueryRow(ctx, "SELECT config_generation FROM hookstride_data.projects WHERE id=$1", tenant.project).Scan(&generation); err != nil {
		t.Fatal(err)
	}
	snapshot := []map[string]any{{"destination_id": dest, "policy": strings.Repeat("11", 32), "cap": 10}}
	publish := `SELECT hookstride_data.publish_scheduled_replay($1,$2,$3::jsonb)`
	if _, err := publisher.Exec(ctx, publish, foreign.project, generation, snapshot); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("foreign publisher scope accepted: %v", err)
	}
	if _, err := publisher.Exec(ctx, publish, tenant.project, generation, snapshot); err != nil {
		t.Fatal(err)
	}
	if _, err := publisher.Exec(ctx, publish, tenant.project, generation+1, snapshot); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("stale generation accepted: %v", err)
	}
	if _, err := publisher.Exec(ctx, publish, tenant.project, generation, []map[string]any{
		{"destination_id": foreign.endpoints[0], "policy": strings.Repeat("11", 32), "cap": 10},
	}); !claimAuthoritySQLState(err, "22023") {
		t.Fatalf("foreign destination accepted: %v", err)
	}
	exec(`UPDATE hookstride_data.events SET status='failed', recovery_replay_count=9,
		recovery_policy=decode(repeat('11',32),'hex'), recovery_failed_at=clock_timestamp()-interval '1 minute',
		recovery_replayed_at=clock_timestamp()-interval '30 seconds',
		recovery_due_at=clock_timestamp()-interval '1 second' WHERE id=$1`, event)
	exec(`DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1`, event)
	exec(`INSERT INTO hookstride_data.delivery_attempts
		(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,failure_type,finished_at)
		VALUES($1,1,503,'failed',0,0,'receiver_http',clock_timestamp()-interval '1 minute')`, event)
	exec(`UPDATE hookstride_data.events SET status='failed', recovery_replay_count=1,
		recovery_policy=decode(repeat('11',32),'hex'), recovery_failed_at=clock_timestamp()-interval '3 minutes',
		recovery_replayed_at=clock_timestamp()-interval '2 minutes',
		recovery_due_at=clock_timestamp()-interval '2 minutes' WHERE id=$1`, blocker)
	exec(`DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1`, blocker)
	exec(`INSERT INTO hookstride_data.delivery_attempts
		(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us,failure_type,finished_at)
		VALUES($1,1,503,'failed',0,0,'receiver_http',clock_timestamp()-interval '3 minutes'),
		      ($1,2,400,'failed',0,0,'receiver_http',clock_timestamp()-interval '2 minutes')`, blocker)

	{
		// Confirm that the repeated-event index supports the exact predicate and
		// due/id ordering. Disable sequential/bitmap alternatives in this small
		// disposable fixture to prove index compatibility independent of row counts.
		planTx, err := admin.Begin(ctx)
		if err != nil {
			t.Fatal(err)
		}
		defer planTx.Rollback(ctx)
		if _, err := planTx.Exec(ctx, "SET LOCAL enable_seqscan=off; SET LOCAL enable_bitmapscan=off", pgx.QueryExecModeSimpleProtocol); err != nil {
			t.Fatal(err)
		}
		plan, err := planTx.Query(ctx, `EXPLAIN (COSTS OFF)
		SELECT e.id FROM hookstride_data.events e
		WHERE e.project_id=$1 AND e.destination_id=$2 AND e.status='failed'
		  AND e.replayed_from IS NULL AND e.recovery_policy=decode(repeat('11',32),'hex')
		  AND e.recovery_due_at<=statement_timestamp()
		  AND e.recovery_due_at>statement_timestamp()-interval '48 hours'
		  AND e.recovery_failed_at>statement_timestamp()-interval '48 hours'
		  AND e.recovery_failed_at<=e.recovery_due_at
		  AND greatest(e.recovery_replay_count,(e.recovery_replayed_at IS NOT NULL)::integer)<10
		ORDER BY e.recovery_due_at,e.id LIMIT 1`, tenant.project, dest)
		if err != nil {
			t.Fatal(err)
		}
		var lines []string
		for plan.Next() {
			var line string
			if err := plan.Scan(&line); err != nil {
				t.Fatal(err)
			}
			lines = append(lines, line)
		}
		plan.Close()
		if err := plan.Err(); err != nil {
			t.Fatal(err)
		}
		joined := strings.Join(lines, "\n")
		if !strings.Contains(joined, "events_repeated_replay_due_idx") || strings.Contains(joined, "Sort") {
			t.Fatalf("repeated due ordering must use the bounded candidate index: %s", joined)
		}
		if err := planTx.Rollback(ctx); err != nil {
			t.Fatal(err)
		}

	}

	query := `SELECT hookstride_data.reserve_scheduled_replay($1,$2)`
	if err := pinned.QueryRow(ctx, query, tenant.project, dest).Scan(new(bool)); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("function must have no worker grant by default: %v", err)
	}
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.reserve_scheduled_replay(uuid,uuid) TO " + pgx.Identifier{workerName}.Sanitize())
	if _, err := pinned.Exec(ctx, `UPDATE hookstride_data.events SET recovery_replay_count=0 WHERE id=$1`, event); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("worker obtained direct replay-count access: %v", err)
	}
	due := postgresStore{pinned}
	if _, err := due.dueScheduledReplayDestinations(ctx, tenant.project, 8); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("due selector must have no worker grant by default: %v", err)
	}
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.due_scheduled_replay_destinations(uuid,integer) TO " + pgx.Identifier{workerName}.Sanitize())
	if rows, err := due.dueScheduledReplayDestinations(ctx, foreign.project, 8); err != nil || len(rows) != 0 {
		t.Fatalf("foreign project disclosed candidates: %v, %v", rows, err)
	}
	if rows, err := due.dueScheduledReplayDestinations(ctx, tenant.project, 9); err != nil || len(rows) != 0 {
		t.Fatalf("oversized request disclosed candidates: %v, %v", rows, err)
	}
	if rows, err := due.dueScheduledReplayDestinations(ctx, tenant.project, 8); err != nil || len(rows) != 1 || rows[0] != dest {
		t.Fatalf("expected sole due destination: %v, %v", rows, err)
	}

	var changed bool
	if err := login.QueryRow(ctx, query, tenant.project, dest).Scan(&changed); err != nil || changed {
		t.Fatalf("unpinned worker was accepted: %t %v", changed, err)
	}
	if err := pinned.QueryRow(ctx, query, foreign.project, foreign.endpoints[0]).Scan(&changed); err != nil || changed {
		t.Fatalf("foreign scope was accepted: %t %v", changed, err)
	}

	tx, err := pinned.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if err := tx.QueryRow(ctx, query, tenant.project, dest).Scan(&changed); err != nil || !changed {
		t.Fatalf("failed to reserve original event: %t %v", changed, err)
	}
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	var count int
	if err := admin.QueryRow(ctx, `SELECT recovery_replay_count FROM hookstride_data.events WHERE id=$1`, event).Scan(&count); err != nil || count != 9 {
		t.Fatalf("rollback did not restore count: %d %v", count, err)
	}

	type receipt struct {
		changed bool
		err     error
	}
	results := make(chan receipt, 2)
	for range 2 {
		go func() {
			var ok bool
			err := pinned.QueryRow(ctx, query, tenant.project, dest).Scan(&ok)
			results <- receipt{ok, err}
		}()
	}
	reservations := 0
	for range 2 {
		res := <-results
		if res.err != nil {
			t.Fatal(res.err)
		}
		if res.changed {
			reservations++
		}
	}
	var queued, accepted int
	if err := admin.QueryRow(ctx, `SELECT e.recovery_replay_count,
		(SELECT count(*) FROM hookstride_data.delivery_outbox WHERE event_id=e.id AND completed_attempts=1),
		(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=e.project_id)
		FROM hookstride_data.events e WHERE id=$1`, event).Scan(&count, &queued, &accepted); err != nil ||
		reservations != 1 || count != 10 || queued != 1 || accepted != 2 {
		t.Fatalf("reservations=%d count=%d queued=%d accepted=%d error=%v", reservations, count, queued, accepted, err)
	}

	var blockedCount int
	var blockedStatus string
	if err := admin.QueryRow(ctx, "SELECT recovery_replay_count,status FROM hookstride_data.events WHERE id=$1", blocker).Scan(&blockedCount, &blockedStatus); err != nil || blockedCount != 1 || blockedStatus != "failed" {
		t.Fatalf("permanent latest attempt was incorrectly reserved: count=%d status=%s error=%v", blockedCount, blockedStatus, err)
	}

	// Use a persisted 2xx with a new live lease. The older event has already
	// been metered and has a terminal receiver 5xx in its retained history.
	probe := seedDelivery(t, ctx, postgresStore{admin}, tenant)
	const lease = "cac886c5-04af-4835-a1a1-6bef3cec3e74"
	exec(`UPDATE hookstride_data.delivery_outbox SET lease_token=$2,
		available_at=clock_timestamp()+interval '20 seconds' WHERE event_id=$1`, probe, lease)
	exec(`INSERT INTO hookstride_data.delivery_attempts
		(event_id,attempt_number,http_status,outcome,event_age_ms,internal_pre_dispatch_us)
		VALUES($1,1,204,'delivered',0,0)`, probe)
	recover := `SELECT hookstride_data.advance_lease_replay($1,$2,0)`
	if err := pinned.QueryRow(ctx, recover, probe, lease).Scan(&changed); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("recovery should not be granted by default: %v", err)
	}
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.advance_lease_replay(uuid,uuid,integer) TO " + pgx.Identifier{workerName}.Sanitize())
	exec("GRANT EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(uuid,bigint,jsonb) TO " + pgx.Identifier{publisherName}.Sanitize())
	for _, policy := range []struct {
		name string
		cap  int
	}{{"flex", 3}, {"team", 10}} {
		exec(`DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1`, event)
		exec(`UPDATE hookstride_data.events SET status='failed', recovery_replay_count=$2
			WHERE id=$1`, event, policy.cap-1)
		if _, err := publisher.Exec(ctx, `SELECT hookstride_data.publish_recovery_replay($1,$2,$3::jsonb)`,
			tenant.project, generation, []map[string]any{
				{"destination_id": dest, "policy": strings.Repeat("11", 32), "plan": policy.name, "cap": policy.cap},
			}); err != nil {
			t.Fatalf("publish %s replay: %v", policy.name, err)
		}
		if err := pinned.QueryRow(ctx, recover, probe, "3abda370-9565-4b7c-b699-f918942724df").Scan(&changed); err != nil || changed {
			t.Fatalf("wrong lease accepted: %t %v", changed, err)
		}
		if err := pinned.QueryRow(ctx, recover, probe, lease).Scan(&changed); err != nil || !changed {
			t.Fatalf("%s recovery reservation: %t %v", policy.name, changed, err)
		}
		exec(`DELETE FROM hookstride_data.delivery_outbox WHERE event_id=$1`, event)
		exec(`UPDATE hookstride_data.events SET status='failed' WHERE id=$1`, event)
		if err := pinned.QueryRow(ctx, recover, probe, lease).Scan(&changed); err != nil || changed {
			t.Fatalf("%s exceeded replay cap: %t %v", policy.name, changed, err)
		}
	}
	if err := admin.QueryRow(ctx, `SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1`, tenant.project).Scan(&accepted); err != nil || accepted != 3 {
		t.Fatalf("recovery altered original event meter: %d %v", accepted, err)
	}
	var consumed int
	if err := admin.QueryRow(ctx, `SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE allocation_id=$1`, allocation).Scan(&consumed); err != nil || consumed != 3 {
		t.Fatalf("recovery altered the workspace grant: %d %v", consumed, err)
	}
	exec(`UPDATE hookstride_data.workspace_intake_grants SET sealed_at=clock_timestamp() WHERE allocation_id=$1`, allocation)
	if err := pinned.QueryRow(ctx, recover, probe, lease).Scan(&changed); err != nil || changed {
		t.Fatalf("sealed grant recovery accepted: %t %v", changed, err)
	}
	if err := pinned.QueryRow(ctx, query, tenant.project, dest).Scan(&changed); err != nil || changed {
		t.Fatalf("sealed grant scheduled reservation accepted: %t %v", changed, err)
	}
	if _, err := publisher.Exec(ctx, publish, tenant.project, generation, snapshot); !claimAuthoritySQLState(err, "42501") {
		t.Fatalf("sealed grant publication accepted: %v", err)
	}
}
