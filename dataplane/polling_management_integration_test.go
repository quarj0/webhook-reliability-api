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

	if _, err := store.poll(ctx, issued.Digest, targetA, 10); !errors.As(err, &pgErr) || pgErr.Code != "HSP03" {
		t.Fatalf("expected HSP03 for rotated-out credential, got %v", err)
	}

	acked, err := store.acknowledgePoll(ctx, rotated.Issued.Digest, targetA, 1)
	if err != nil || acked != 1 {
		t.Fatalf("acknowledgePoll with rotated credential acked=%d err=%v", acked, err)
	}
}