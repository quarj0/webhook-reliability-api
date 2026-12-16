package main

import (
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestPollingStreamFoundation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	// The disposable transaction rolls back all synthetic polling state
	// and the temporary HTTP-only constraint relaxation.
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
	reject := func(query string, code string, args ...any) {
		t.Helper()
		exec("SAVEPOINT rejected")
		_, err := tx.Exec(ctx, query, args...)
		exec("ROLLBACK TO SAVEPOINT rejected")
		exec("RELEASE SAVEPOINT rejected")
		var pgErr *pgconn.PgError
		if !errors.As(err, &pgErr) || pgErr.Code != code {
			t.Fatalf("expected SQLSTATE %s, got %v", code, err)
		}
	}
	reject(`INSERT INTO hookstride_data.polling_streams(project_id,destination_id)
		VALUES($1::uuid,$2::uuid)`, "23503", tenant.project, tenant.endpoints[0])
	exec("ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only")
	var destination string
	if err := tx.QueryRow(ctx, `
		INSERT INTO hookstride_data.destinations(project_id,id,transport)
		VALUES($1::uuid,gen_random_uuid(),'polling') RETURNING id::text
	`, tenant.project).Scan(&destination); err != nil {
		t.Fatal(err)
	}
	exec(`INSERT INTO hookstride_data.polling_streams(project_id,destination_id)
		VALUES($1::uuid,$2::uuid)`, tenant.project, destination)
	event := func(project, dest string) string {
		t.Helper()
		var id string
		if err := tx.QueryRow(ctx, `
			INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
			VALUES($1::uuid,$2::uuid,'poll.fixture','{}'::jsonb) RETURNING id::text
		`, project, dest).Scan(&id); err != nil {
			t.Fatal(err)
		}
		return id
	}
	publish := func(id string, want int64) {
		t.Helper()
		var position int64
		if err := tx.QueryRow(ctx, `
			SELECT hookstride_data.publish_polling_item($1::uuid,$2::uuid,$3::uuid)
		`, tenant.project, destination, id).Scan(&position); err != nil || position != want {
			t.Fatalf("position=%d want=%d err=%v", position, want, err)
		}
	}
	first := event(tenant.project, destination)
	second := event(tenant.project, destination)
	foreign := event(other.project, other.endpoints[0])
	publish(first, 1)
	publish(first, 1)
	reject(`SELECT hookstride_data.publish_polling_item($1::uuid,$2::uuid,$3::uuid)`,
		"23514", tenant.project, destination, foreign)
	exec("SAVEPOINT publication")
	publish(second, 2)
	exec("ROLLBACK TO SAVEPOINT publication")
	exec("RELEASE SAVEPOINT publication")
	publish(second, 2)
	var next, count int64
	if err := tx.QueryRow(ctx, `
		SELECT next_position,(SELECT count(*) FROM hookstride_data.polling_items
			WHERE project_id=$1::uuid AND destination_id=$2::uuid)
		FROM hookstride_data.polling_streams WHERE project_id=$1::uuid AND destination_id=$2::uuid
	`, tenant.project, destination).Scan(&next, &count); err != nil || next != 3 || count != 2 {
		t.Fatalf("next=%d items=%d err=%v", next, count, err)
	}
	exec(`INSERT INTO hookstride_data.polling_consumers(project_id,destination_id,name)
		VALUES($1::uuid,$2::uuid,'first'),($1::uuid,$2::uuid,'second')`, tenant.project, destination)
	reject(`UPDATE hookstride_data.polling_consumers SET acknowledged_position=1
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND name='first'`,
		"23514", tenant.project, destination)
	reject("DELETE FROM hookstride_data.events WHERE id=$1::uuid", "23503", first)
	var consumer, another string
	for name, id := range map[string]*string{"first": &consumer, "second": &another} {
		if err := tx.QueryRow(ctx, `
			SELECT id::text FROM hookstride_data.polling_consumers
			WHERE project_id=$1::uuid AND destination_id=$2::uuid AND name=$3
		`, tenant.project, destination, name).Scan(id); err != nil {
			t.Fatal(err)
		}
	}
	const read = "SELECT item_position FROM hookstride_data.read_polling_batch($1::uuid,$2::uuid,$3::uuid,$4)"
	const ack = "SELECT hookstride_data.acknowledge_polling_position($1::uuid,$2::uuid,$3::uuid,$4)"
	checkRead := func(id string, want int64) {
		t.Helper()
		var got int64
		if err := tx.QueryRow(ctx, read, tenant.project, destination, id, 1).Scan(&got); err != nil || got != want {
			t.Fatalf("read position=%d want=%d err=%v", got, want, err)
		}
	}
	checkAck := func(id string, requested, want int64) {
		t.Helper()
		var got int64
		if err := tx.QueryRow(ctx, ack, tenant.project, destination, id, requested).Scan(&got); err != nil || got != want {
			t.Fatalf("ack position=%d want=%d err=%v", got, want, err)
		}
	}
	reject(read, "22023", tenant.project, destination, consumer, 101)
	reject(read, "P0002", other.project, destination, consumer, 1)
	reject(ack, "HSP02", tenant.project, destination, consumer, 1)
	checkRead(consumer, 1)
	checkRead(consumer, 1) // Unacknowledged events remain available.
	reject(ack, "HSP02", tenant.project, destination, consumer, 2)
	checkAck(consumer, 1, 1)
	checkAck(consumer, 0, 1) // A delayed acknowledgement cannot rewind progress.
	checkRead(consumer, 2)
	checkRead(another, 1) // Independent consumer progress.
	checkAck(consumer, 2, 2)
	var empty int
	if err := tx.QueryRow(ctx, "SELECT count(*) FROM ("+read+") AS batch", tenant.project, destination, consumer, 1).Scan(&empty); err != nil || empty != 0 {
		t.Fatalf("acknowledged stream count=%d err=%v", empty, err)
	}
	// Simulate a future retention transaction. A lagging consumer must receive
	// an explicit gap instead of silently skipping its unacknowledged event.
	exec("DELETE FROM hookstride_data.polling_items WHERE project_id=$1::uuid AND destination_id=$2::uuid AND position=1", tenant.project, destination)
	exec("UPDATE hookstride_data.polling_streams SET retained_from=2 WHERE project_id=$1::uuid AND destination_id=$2::uuid", tenant.project, destination)
	reject(read, "HSP01", tenant.project, destination, another, 1)
}
