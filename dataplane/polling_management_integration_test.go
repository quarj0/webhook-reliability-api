package main

import (
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestPollingManagementStoreEndToEnd(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 10)
	other := seedTenant(t, ctx, pool, 10)
	store := postgresStore{db: pool}

	// Relax the HTTP-only fence only inside this disposable test database.
	if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		steps := []string{
			"DELETE FROM hookstride_data.polling_credentials WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_items WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_consumers WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.polling_streams WHERE project_id=$1::uuid",
			"DELETE FROM hookstride_data.events WHERE project_id=$1::uuid AND destination_id IN (SELECT id FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling')",
			"DELETE FROM hookstride_data.destinations WHERE project_id=$1::uuid AND transport='polling'",
		}
		for _, stmt := range steps {
			if _, err := pool.Exec(ctx, stmt, tenant.project); err != nil {
				t.Errorf("cleanup %q failed: %v", stmt, err)
			}
		}
		if _, err := pool.Exec(ctx, "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_http_transport_only CHECK (transport = 'http')"); err != nil {
			t.Errorf("restore go_destination_http_transport_only failed: %v", err)
		}
	})
	var destination string
	if err := pool.QueryRow(ctx, `
		INSERT INTO hookstride_data.destinations(project_id,id,transport)
		VALUES($1::uuid,gen_random_uuid(),'polling') RETURNING id::text
	`, tenant.project).Scan(&destination); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
		INSERT INTO hookstride_data.polling_streams(project_id,destination_id,consumer_group_limit)
		VALUES($1::uuid,$2::uuid,2)
	`, tenant.project, destination); err != nil {
		t.Fatal(err)
	}

	var eventID string
	if err := pool.QueryRow(ctx, `
		INSERT INTO hookstride_data.events(project_id,destination_id,event_type,payload)
		VALUES($1::uuid,$2::uuid,'invoice.paid','{"ok":true}'::jsonb) RETURNING id::text
	`, tenant.project, destination).Scan(&eventID); err != nil {
		t.Fatal(err)
	}
	var publishedPos int64
	if err := pool.QueryRow(ctx, `
		SELECT hookstride_data.publish_polling_item($1::uuid,$2::uuid,$3::uuid)
	`, tenant.project, destination, eventID).Scan(&publishedPos); err != nil || publishedPos != 1 {
		t.Fatalf("publish_polling_item pos=%d err=%v", publishedPos, err)
	}

	// Cross-tenant creation must fail before any consumer row is created.
	if _, err := store.createPollingConsumer(ctx, other.project, destination, "foreign"); err == nil {
		t.Fatal("expected cross-tenant createPollingConsumer to fail")
	}

	consumerA, err := store.createPollingConsumer(ctx, tenant.project, destination, "worker-a")
	if err != nil {
		t.Fatalf("createPollingConsumer worker-a: %v", err)
	}
	consumerB, err := store.createPollingConsumer(ctx, tenant.project, destination, "worker-b")
	if err != nil {
		t.Fatalf("createPollingConsumer worker-b: %v", err)
	}

	// Group limit of 2 must reject a third consumer.
	var pgErr *pgconn.PgError
	if _, err := store.createPollingConsumer(ctx, tenant.project, destination, "worker-c"); !errors.As(err, &pgErr) || pgErr.Code != "HSP04" {
		t.Fatalf("expected HSP04 for 3rd consumer, got %v", err)
	}

	// Issue a read+ack credential and verify real poll + ack through Go store.
	exp := time.Now().UTC().Add(time.Hour)
	issued, err := store.issuePollingCredential(ctx, issuePollingCredentialParams{
		ProjectID:     tenant.project,
		DestinationID: destination,
		ConsumerID:    consumerA,
		AllowRead:     true,
		AllowAck:      true,
		ExpiresAt:     exp,
	})
	if err != nil {
		t.Fatalf("issuePollingCredential: %v", err)
	}

	targetA := pollingTarget{project: tenant.project, destination: destination, consumer: consumerA}
	events, err := store.poll(ctx, issued.Digest, targetA, 10)
	if err != nil || len(events) != 1 || events[0].ID != eventID || events[0].Position != 1 {
		t.Fatalf("poll got %+v err=%v", events, err)
	}

	// Cross-consumer revocation must return false and leave issued active.
	if revoked, err := store.revokePollingCredential(ctx, tenant.project, destination, consumerB, issued.Digest); err != nil || revoked {
		t.Fatalf("cross-consumer revoke=%v err=%v", revoked, err)
	}

	// Atomic rotation: new credential works immediately, old credential returns HSP03.
	rotated, err := store.rotatePollingCredential(ctx, issuePollingCredentialParams{
		ProjectID:     tenant.project,
		DestinationID: destination,
		ConsumerID:    consumerA,
		AllowRead:     true,
		AllowAck:      true,
		ExpiresAt:     exp.Add(time.Hour),
	}, issued.Digest)
	if err != nil || !rotated.RevokedPrevious {
		t.Fatalf("rotatePollingCredential revoked=%v err=%v", rotated.RevokedPrevious, err)
	}

	// Repeated rotation with the already-revoked digest must fail without minting another key.
	if _, err := store.rotatePollingCredential(ctx, issuePollingCredentialParams{
		ProjectID:     tenant.project,
		DestinationID: destination,
		ConsumerID:    consumerA,
		AllowRead:     true,
		AllowAck:      true,
		ExpiresAt:     exp.Add(2 * time.Hour),
	}, issued.Digest); !errors.Is(err, errPollingCredentialUnavailable) {
		t.Fatalf("expected errPollingCredentialUnavailable on repeated rotation, got %v", err)
	}

	if _, err := store.poll(ctx, issued.Digest, targetA, 10); !errors.As(err, &pgErr) || pgErr.Code != "HSP03" {
		t.Fatalf("expected HSP03 for rotated-out credential, got %v", err)
	}

	acked, err := store.acknowledgePoll(ctx, rotated.Issued.Digest, targetA, 1)
	if err != nil || acked != 1 {
		t.Fatalf("acknowledgePoll with rotated credential acked=%d err=%v", acked, err)
	}

	// Hold the stream until the locked predecessor expires during issuance.
	blocker, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer blocker.Rollback(ctx)
	if _, err := blocker.Exec(ctx, `SELECT 1 FROM hookstride_data.polling_streams
		WHERE project_id=$1 AND destination_id=$2 FOR UPDATE`, tenant.project, destination); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE hookstride_data.polling_credentials
		SET expires_at=clock_timestamp()+interval '2 seconds' WHERE digest=$1`, rotated.Issued.Digest[:]); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() {
		_, err := store.rotatePollingCredential(ctx, issuePollingCredentialParams{
			ProjectID: tenant.project, DestinationID: destination, ConsumerID: consumerA,
			AllowRead: true, AllowAck: true, ExpiresAt: exp.Add(2 * time.Hour),
		}, rotated.Issued.Digest)
		done <- err
	}()
	for {
		var blocked, expired bool
		if err := blocker.QueryRow(ctx, `SELECT EXISTS (
			SELECT 1 FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
		), expires_at <= clock_timestamp() FROM hookstride_data.polling_credentials WHERE digest=$1`,
			rotated.Issued.Digest[:]).Scan(&blocked, &expired); err != nil {
			t.Fatal(err)
		}
		if expired {
			if !blocked {
				t.Fatal("rotation did not wait for the stream lock")
			}
			break
		}
		time.Sleep(20 * time.Millisecond)
	}
	if err := blocker.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if err := <-done; !errors.Is(err, errPollingCredentialUnavailable) {
		t.Fatalf("rotation after expiry: %v", err)
	}
	var count int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM hookstride_data.polling_credentials
		WHERE project_id=$1 AND destination_id=$2 AND consumer_id=$3 AND revoked_at IS NULL`,
		tenant.project, destination, consumerA).Scan(&count); err != nil || count != 1 {
		t.Fatalf("expected only the expired predecessor, count=%d err=%v", count, err)
	}
}
