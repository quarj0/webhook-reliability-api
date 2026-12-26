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
	const createGroup = `INSERT INTO hookstride_data.polling_consumers(project_id,destination_id,name)
		VALUES($1::uuid,$2::uuid,$3)`
	const setLimit = `UPDATE hookstride_data.polling_streams SET consumer_group_limit=$3
		WHERE project_id=$1::uuid AND destination_id=$2::uuid`
	checkCount := func(want int) {
		t.Helper()
		var got int
		if err := tx.QueryRow(ctx, `
			SELECT consumer_group_count FROM hookstride_data.polling_streams
			WHERE project_id=$1::uuid AND destination_id=$2::uuid
		`, tenant.project, destination).Scan(&got); err != nil || got != want {
			t.Fatalf("consumer group count=%d want=%d err=%v", got, want, err)
		}
	}
	// Unpublished plan allocation fails closed. Approved Free limit is one.
	reject(createGroup, "HSP04", tenant.project, destination, "first")
	exec(setLimit, tenant.project, destination, 1)
	exec(createGroup, tenant.project, destination, "first")
	reject(createGroup, "HSP04", tenant.project, destination, "second")
	exec(createGroup+" ON CONFLICT DO NOTHING", tenant.project, destination, "first")
	checkCount(1)
	// Flex permits three, and rollback must not leak a reserved group.
	exec(setLimit, tenant.project, destination, 3)
	exec(createGroup, tenant.project, destination, "second")
	exec("SAVEPOINT consumer_creation")
	exec(createGroup, tenant.project, destination, "third")
	checkCount(3)
	exec("ROLLBACK TO SAVEPOINT consumer_creation")
	exec("RELEASE SAVEPOINT consumer_creation")
	checkCount(2)
	exec(createGroup, tenant.project, destination, "third")
	reject(createGroup, "HSP04", tenant.project, destination, "fourth")
	exec(`DELETE FROM hookstride_data.polling_consumers
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND name='third'`, tenant.project, destination)
	checkCount(2)
	exec(setLimit, tenant.project, destination, 1)
	reject(createGroup, "HSP04", tenant.project, destination, "new")
	checkCount(2) // A downgrade does not delete existing consumers.
	reject(`UPDATE hookstride_data.polling_consumers SET id=gen_random_uuid()
		WHERE project_id=$1::uuid AND destination_id=$2::uuid AND name='first'`,
		"23514", tenant.project, destination)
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
	// A historical oversized front item must never advance either cursor.
	exec("SAVEPOINT bounded_history")
	exec("UPDATE hookstride_data.events SET payload=$2::jsonb WHERE id=$1", first, numericExpansionFixture(9))
	reject(read, "HSP07", tenant.project, destination, consumer, 1)
	reject("SELECT item_position FROM hookstride_data.read_polling_batch_bounded($1::uuid,$2::uuid,$3::uuid,$4,$5)", "HSP07", tenant.project, destination, consumer, 1, 4194304)
	var historicalDelivered, historicalAcknowledged int
	if err := tx.QueryRow(ctx, "SELECT delivered_position,acknowledged_position FROM hookstride_data.polling_consumers WHERE id=$1", consumer).Scan(&historicalDelivered, &historicalAcknowledged); err != nil || historicalDelivered != 0 || historicalAcknowledged != 0 {
		t.Fatalf("unavailable item advanced cursor: %d %d %v", historicalDelivered, historicalAcknowledged, err)
	}
	exec("ROLLBACK TO SAVEPOINT bounded_history")
	exec("UPDATE hookstride_data.events SET payload=$2::jsonb WHERE id=$1", second, numericExpansionFixture(9))
	var prefixCount, prefixPosition int
	if err := tx.QueryRow(ctx, `SELECT count(*),max(item_position)
	FROM hookstride_data.read_polling_batch_bounded($1::uuid,$2::uuid,$3::uuid,2,4194304)`,
		tenant.project, destination, consumer).Scan(&prefixCount, &prefixPosition); err != nil || prefixCount != 1 || prefixPosition != 1 {
		t.Fatalf("safe prefix not preserved before unavailable item: %d %d %v", prefixCount, prefixPosition, err)
	}
	exec("ROLLBACK TO SAVEPOINT bounded_history")
	exec("RELEASE SAVEPOINT bounded_history")
	checkRead(consumer, 1)
	checkRead(consumer, 1) // Unacknowledged events remain available.
	// Synthetic digests, not usable API tokens. Each grant is independently
	// bound to this consumer and expires or revokes without touching offsets.
	readDigest, ackDigest := make([]byte, 32), make([]byte, 32)
	readDigest[0], ackDigest[0] = 1, 2
	exec(`INSERT INTO hookstride_data.polling_credentials
		(digest,project_id,destination_id,consumer_id,can_read,can_ack,expires_at)
		VALUES($1,$3::uuid,$4::uuid,$5::uuid,true,false,now()+interval '1 hour'),
		      ($2,$3::uuid,$4::uuid,$5::uuid,false,true,now()+interval '1 hour')`,
		readDigest, ackDigest, tenant.project, destination, consumer)
	const securedRead = "SELECT item_position FROM hookstride_data.poll_with_credential($1,$2::uuid,$3::uuid,$4::uuid,$5)"
	const securedAck = "SELECT hookstride_data.ack_with_credential($1,$2::uuid,$3::uuid,$4::uuid,$5)"
	var position int64
	if err := tx.QueryRow(ctx, securedRead, readDigest, tenant.project, destination, consumer, 1).Scan(&position); err != nil || position != 1 {
		t.Fatalf("authorized poll=%d err=%v", position, err)
	}
	reject(securedRead, "HSP03", ackDigest, tenant.project, destination, consumer, 1)
	reject(securedAck, "HSP03", readDigest, tenant.project, destination, consumer, 1)
	reject(securedRead, "HSP03", readDigest, tenant.project, destination, another, 1)
	reject(securedRead, "HSP03", readDigest, other.project, destination, consumer, 1)
	if err := tx.QueryRow(ctx, securedAck, ackDigest, tenant.project, destination, consumer, 1).Scan(&position); err != nil || position != 1 {
		t.Fatalf("authorized ack=%d err=%v", position, err)
	}
	exec("UPDATE hookstride_data.polling_credentials SET revoked_at=now() WHERE digest=$1", readDigest)
	reject(securedRead, "HSP03", readDigest, tenant.project, destination, consumer, 1)
	exec("UPDATE hookstride_data.polling_credentials SET created_at=now()-interval '2 hours',expires_at=now()-interval '1 hour' WHERE digest=$1", ackDigest)
	reject(securedAck, "HSP03", ackDigest, tenant.project, destination, consumer, 1)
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
	// Management is internal and must use the authoritative stream capacity.
	const provision = "SELECT hookstride_data.create_polling_consumer($1::uuid,$2::uuid,$3)::text"
	reject(provision, "HSP04", tenant.project, destination, "new")
	reject(provision, "P0002", other.project, destination, "foreign")
	exec(setLimit, tenant.project, destination, 3)
	var newConsumer string
	if err := tx.QueryRow(ctx, provision, tenant.project, destination, "new").Scan(&newConsumer); err != nil {
		t.Fatal(err)
	}
	checkCount(3)
	checkRead(newConsumer, 2) // Starts at the oldest retained position.
	const issue = "SELECT hookstride_data.issue_polling_credential($1::uuid,$2::uuid,$3::uuid,$4,$5,$6,now()+interval '1 hour')"
	const revoke = "SELECT hookstride_data.revoke_polling_credential($1::uuid,$2::uuid,$3::uuid,$4)"
	newDigest := make([]byte, 32)
	newDigest[0] = 3
	reject(issue, "22023", tenant.project, destination, newConsumer, newDigest, false, false)
	reject(issue, "P0002", other.project, destination, newConsumer, newDigest, true, true)
	exec(issue, tenant.project, destination, newConsumer, newDigest, true, true)
	if err := tx.QueryRow(ctx, securedRead, newDigest, tenant.project, destination, newConsumer, 1).Scan(&position); err != nil || position != 2 {
		t.Fatalf("issued credential read=%d err=%v", position, err)
	}
	var revoked bool
	if err := tx.QueryRow(ctx, revoke, tenant.project, destination, another, newDigest).Scan(&revoked); err != nil || revoked {
		t.Fatalf("foreign revocation=%v err=%v", revoked, err)
	}
	if err := tx.QueryRow(ctx, revoke, tenant.project, destination, newConsumer, newDigest).Scan(&revoked); err != nil || !revoked {
		t.Fatalf("revocation=%v err=%v", revoked, err)
	}
	reject(securedRead, "HSP03", newDigest, tenant.project, destination, newConsumer, 1)
}
