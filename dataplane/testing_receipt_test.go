package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestTestingCallbackReceiptIsolation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	production := seedTenant(t, ctx, pool, 10)
	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	exec := func(query string, args ...any) {
		t.Helper()
		if _, err := tx.Exec(ctx, query, args...); err != nil {
			t.Fatal(err)
		}
	}
	reject := func(code, query string, args ...any) {
		t.Helper()
		exec("SAVEPOINT rejected")
		_, err := tx.Exec(ctx, query, args...)
		exec("ROLLBACK TO SAVEPOINT rejected")
		var e *pgconn.PgError
		if !errors.As(err, &e) || e.Code != code {
			t.Fatalf("expected %s, got %v", code, err)
		}
		exec("RELEASE SAVEPOINT rejected")
	}
	const prepare = `INSERT INTO hookstride_data.testing_intake_projects(project_id,workspace_id) VALUES($1,$2)`
	const record = `SELECT receipt_id::text, accepted FROM hookstride_data.record_testing_callback($1,$2,$3,$4)`
	const workspace = "11111111-1111-4111-8111-111111111111"
	const first = "22222222-2222-4222-8222-222222222222"
	const second = "33333333-3333-4333-8333-333333333333"
	const source = "44444444-4444-4444-8444-444444444444"
	const activation = "55555555-5555-4555-8555-555555555555"
	firstIdentity := make([]byte, 32)
	secondIdentity := append([]byte{1}, make([]byte, 31)...)
	reject("23503", prepare, production.project, workspace)
	reject("HSB02", record, production.project, source, activation, firstIdentity)

	// Only this transaction sees future Testing projects. No commit is allowed.
	exec("ALTER TABLE hookstride_data.projects DROP CONSTRAINT go_project_environment_production_only")
	for _, id := range []string{first, second} {
		exec("INSERT INTO hookstride_data.projects(id,environment) VALUES($1,'testing')", id)
		exec(prepare, id, workspace)
	}
	exec(`INSERT INTO hookstride_data.testing_callback_sources(source_id,project_id,activation_id,expires_at)
		VALUES($1,$2,$3,now()+interval '1 hour')`, source, first, activation)
	reject("HSB02", record, first, source, activation, firstIdentity)
	reject("HSB02", record, second, source, activation, firstIdentity)
	reject("HSB02", record, first, source, second, firstIdentity)
	reject("22023", record, first, source, activation, []byte{1})
	exec(`INSERT INTO hookstride_data.testing_intake_grants(workspace_id,month,allocated,expires_at)
		VALUES($1,date_trunc('month',now() AT TIME ZONE 'UTC')::date,1,now()+interval '1 hour')`, workspace)
	exec(`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
		VALUES($1,date_trunc('month',now() AT TIME ZONE 'UTC')::date,10,now()+interval '1 hour')`, workspace)

	var id, retry string
	var accepted bool
	if err := tx.QueryRow(ctx, record, first, source, activation, firstIdentity).Scan(&id, &accepted); err != nil || !accepted {
		t.Fatalf("first receipt failed: %s %v %v", id, accepted, err)
	}
	if err := tx.QueryRow(ctx, record, first, source, activation, firstIdentity).Scan(&retry, &accepted); err != nil || accepted || retry != id {
		t.Fatalf("retry must return original receipt without a debit: %s %v %v", retry, accepted, err)
	}
	reject("HS429", record, first, source, activation, secondIdentity)
	exec("SAVEPOINT stale_at_commit")
	exec("UPDATE hookstride_data.testing_callback_sources SET expires_at=now()-interval '1 second' WHERE source_id=$1", source)
	reject("HSB02", "SET CONSTRAINTS hookstride_data.testing_callback_authority_on_commit IMMEDIATE")
	exec("ROLLBACK TO SAVEPOINT stale_at_commit")
	exec("RELEASE SAVEPOINT stale_at_commit")
	exec("SAVEPOINT grant_expired_at_commit")
	exec("UPDATE hookstride_data.testing_intake_grants SET expires_at=now()-interval '1 second' WHERE workspace_id=$1", workspace)
	reject("HSB02", "SET CONSTRAINTS hookstride_data.testing_callback_authority_on_commit IMMEDIATE")
	exec("ROLLBACK TO SAVEPOINT grant_expired_at_commit")
	exec("RELEASE SAVEPOINT grant_expired_at_commit")
	exec("SET CONSTRAINTS hookstride_data.testing_callback_authority_on_commit IMMEDIATE")
	exec("UPDATE hookstride_data.testing_callback_sources SET expires_at=now()-interval '1 second' WHERE source_id=$1", source)
	reject("HSB02", record, first, source, activation, firstIdentity)

	var testUnits, prodUnits, receipts, events, outbox, attempts, ingress int
	if err := tx.QueryRow(ctx, `SELECT
		(SELECT consumed FROM hookstride_data.testing_intake_grants WHERE workspace_id=$1),
		(SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1),
		(SELECT count(*) FROM hookstride_data.testing_callback_receipts WHERE project_id=$2 AND execution='simulated'),
		(SELECT count(*) FROM hookstride_data.events WHERE project_id=$2),
		(SELECT count(*) FROM hookstride_data.delivery_outbox o JOIN hookstride_data.events e ON e.id=o.event_id WHERE e.project_id=$2),
		(SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$2),
		(SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$2)`, workspace, first).
		Scan(&testUnits, &prodUnits, &receipts, &events, &outbox, &attempts, &ingress); err != nil {
		t.Fatal(err)
	}
	if testUnits != 1 || prodUnits != 0 || receipts != 1 || events != 0 || outbox != 0 || attempts != 0 || ingress != 0 {
		t.Fatalf("unexpected side effects: testing=%d production=%d receipts=%d events=%d outbox=%d attempts=%d inbound=%d",
			testUnits, prodUnits, receipts, events, outbox, attempts, ingress)
	}
	// Unbinding the Testing fixture removes only its local source/receipt.
	// Workspace quota consumption remains authoritative, not reset by teardown.
	exec("DELETE FROM hookstride_data.testing_intake_projects WHERE project_id=$1", first)
	if err := tx.QueryRow(ctx, `SELECT
		(SELECT count(*) FROM hookstride_data.testing_callback_sources WHERE project_id=$1),
		(SELECT count(*) FROM hookstride_data.testing_callback_receipts WHERE project_id=$1),
		(SELECT consumed FROM hookstride_data.testing_intake_grants WHERE workspace_id=$2),
		(SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$2)`, first, workspace).
		Scan(&events, &receipts, &testUnits, &prodUnits); err != nil {
		t.Fatal(err)
	}
	if events != 0 || receipts != 0 || testUnits != 1 || prodUnits != 0 {
		t.Fatalf("Testing teardown crossed its boundary: sources=%d receipts=%d testing=%d production=%d",
			events, receipts, testUnits, prodUnits)
	}

}
