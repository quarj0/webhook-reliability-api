package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestSingleSubmissionReturnsRetainedEventAndKeepsCompactReceipt(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	owner := seedTenant(t, ctx, pool, 1)
	server := httptest.NewServer(api{writes: store, reads: store, publicV2API: true}.routes())
	defer server.Close()

	const key = "submission-record"
	payload := json.RawMessage(`{"value":"fixture-payload"}`)
	body, err := json.Marshal(delivery{owner.endpoints[0], "task.updated", payload})
	if err != nil {
		t.Fatal(err)
	}
	submit := func(want int) []byte {
		t.Helper()
		status, raw, err := call(server.Client(), server.URL, http.MethodPost, "/api/v2/events/", owner.key, key, body)
		if err != nil || status != want {
			t.Fatalf("submission returned HTTP %d, want %d: %v (%s)", status, want, err, raw)
		}
		return raw
	}
	initial := submit(http.StatusCreated)
	var accepted newEventRecord
	if err := json.Unmarshal(initial, &accepted); err != nil || accepted.ID == "" ||
		accepted.Endpoint != owner.endpoints[0] || accepted.Status != "pending" ||
		accepted.IdempotencyKey == nil || *accepted.IdempotencyKey != key ||
		accepted.CreatedAt.IsZero() || accepted.DeliveredAt != nil || accepted.NextAttemptAt != nil ||
		accepted.AttemptCount != 0 || accepted.Attempts == nil || len(accepted.Attempts) != 0 ||
		string(accepted.Payload) != string(payload) {
		t.Fatalf("initial response did not contain the accepted event: %s (%v)", initial, err)
	}
	job, err := store.claimDelivery(ctx, destinationScope{owner.project, owner.endpoints[0]}, deliveryLease)
	if err != nil || job == nil || job.id != accepted.ID {
		t.Fatalf("could not claim accepted event: %v", err)
	}
	code := http.StatusNoContent
	if wrote, err := store.finishDelivery(ctx, *job, deliveryResult{outcome: "delivered", status: &code}); !wrote || err != nil {
		t.Fatalf("could not record delivery: %v", err)
	}
	var refreshed newEventRecord
	current := submit(http.StatusOK)
	if err := json.Unmarshal(current, &refreshed); err != nil || refreshed.ID != accepted.ID ||
		refreshed.Status != "delivered" || refreshed.DeliveredAt == nil ||
		refreshed.AttemptCount != 1 || len(refreshed.Attempts) != 1 {
		t.Fatalf("duplicate did not return current delivery details: %s (%v)", current, err)
	}
	var storedPayload bool
	err = pool.QueryRow(ctx, `SELECT (result->0) ? 'payload'
		FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid AND idempotency_key=$2`,
		owner.project, key).Scan(&storedPayload)
	if err != nil || storedPayload {
		t.Fatalf("receipt must exclude payloads: %v", err)
	}
	if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.delivery_attempts WHERE event_id=$1::uuid", accepted.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "DELETE FROM hookstride_data.events WHERE id=$1::uuid", accepted.ID); err != nil {
		t.Fatal(err)
	}
	var receipt map[string]json.RawMessage
	if err := json.Unmarshal(submit(http.StatusOK), &receipt); err != nil || string(receipt["id"]) != `"`+accepted.ID+`"` || receipt["payload"] != nil {
		t.Fatalf("pruned event did not return its compact receipt: %v", err)
	}
}
