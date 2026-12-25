package main

import (
	"crypto/sha256"
	"encoding/json"
	"testing"
)

func TestRetentionKeepsPendingAndPreservesPrunedReceipts(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 3)
	other := seedTenant(t, ctx, pool, 3)
	digest := sha256.Sum256([]byte(tenant.key))
	input := acceptance{
		Key: "retained", Scope: tenant.endpoints[0], WithDetail: true,
		Fingerprint: sha256.Sum256([]byte("fixture")),
		Deliveries:  []delivery{{tenant.endpoints[0], "booking.confirmed", json.RawMessage(`{}`)}},
	}
	accepted, _, err := store.accept(ctx, digest, input)
	if err != nil {
		t.Fatal(err)
	}
	old := accepted[0].ID
	pending := seedDelivery(t, ctx, store, tenant)
	foreign := seedDelivery(t, ctx, store, other)
	if _, err := pool.Exec(ctx, `
UPDATE hookstride_data.events SET created_at = now() - interval '8 days'
WHERE id IN ($1::uuid, $2::uuid, $3::uuid)`, old, pending, foreign); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
UPDATE hookstride_data.events SET status = 'failed' WHERE id IN ($1::uuid, $2::uuid)`, old, foreign); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
DELETE FROM hookstride_data.delivery_outbox WHERE event_id IN ($1::uuid, $2::uuid)`, old, foreign); err != nil {
		t.Fatal(err)
	}
	if deleted, _, err := pruneDeliveryHistory(ctx, pool, tenant.project); err != nil || deleted != 1 {
		t.Fatalf("retention deleted %d events: %v", deleted, err)
	}
	repeated, duplicate, err := store.accept(ctx, digest, input)
	if err != nil || !duplicate || repeated[0].ID != old {
		t.Fatalf("pruned receipt was not retained: %v", err)
	}
	var kept int
	if err := pool.QueryRow(ctx, `
SELECT count(*) FROM hookstride_data.events WHERE id IN ($1::uuid, $2::uuid)
`, pending, foreign).Scan(&kept); err != nil || kept != 2 {
		t.Fatalf("retention changed pending or unrelated tenant events: %d, %v", kept, err)
	}
}
