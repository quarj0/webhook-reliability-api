package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
)

func TestProviderBatchEventShapesAndRetryIdentity(t *testing.T) {
	const destination = "00000000-0000-0000-0000-000000000123"
	for _, tc := range []struct{ provider, body, event string }{
		{"gocardless", `{"events":[{"id":"EV1","resource_type":"payments","action":"confirmed"},{"id":"EV2","resource_type":"payments","action":"confirmed"}]}`, "payments.confirmed"},
		{"hubspot", `[{"eventId":1,"subscriptionType":"contact.creation","objectId":100},{"eventId":1,"subscriptionType":"contact.creation","objectId":200}]`, "contact.creation"},
		{"okta", `{"data":{"events":[{"uuid":"E1","eventType":"user.session.start"},{"uuid":"E2","eventType":"user.session.start"}]}}`, "user.session.start"},
	} {
		t.Run(tc.provider, func(t *testing.T) {
			source := inboundSource{Provider: tc.provider, Routes: []inboundRoute{{Pattern: tc.event, Destination: destination}}}
			events, err := parseInboundBatch(source, []byte(tc.body))
			if err != nil || len(events) != 2 || events[0].Key == events[1].Key {
				t.Fatalf("expected two distinct provider events: %v", err)
			}
			for _, e := range events {
				if e.Type != tc.event || len(e.Destinations) != 1 || e.Destinations[0] != destination {
					t.Fatal("event was not routed to its configured destination")
				}
			}
		})
	}
	s := inboundSource{Provider: "hubspot"}
	first, err := parseInboundBatch(s, []byte(`[{"eventId":1,"subscriptionType":"contact.creation","attemptNumber":0}]`))
	if err != nil {
		t.Fatal(err)
	}
	retry, err := parseInboundBatch(s, []byte(`[{"attemptNumber":1,"subscriptionType":"contact.creation","eventId":1}]`))
	if err != nil || first[0].Key != retry[0].Key || first[0].Fingerprint != retry[0].Fingerprint {
		t.Fatal("HubSpot callback retry changed the event's identity")
	}
	if _, err := parseInboundBatch(s, []byte("["+strings.Repeat("{},", maxInboundBatch)+"{}]")); err == nil {
		t.Fatal("oversized batch was accepted")
	}
}

func TestProviderBatchesRemainCatalogOnlyForManagedSetup(t *testing.T) {
	for _, provider := range []string{"gocardless", "hubspot", "okta"} {
		if validManagedProvider(inboundSource{Provider: provider, Routes: []inboundRoute{{Pattern: "*"}}}, true) {
			t.Fatalf("%s was promoted from catalog metadata to live setup", provider)
		}
	}
}

func TestProviderBatchQuotaIsAtomicAndRetriesDoNotCharge(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 1)
	source := inboundSource{
		ID: tenant.endpoints[1], Project: tenant.project, Provider: "gocardless",
		Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}},
	}
	events, err := parseInboundBatch(source, []byte(`{"events":[{"id":"EV2","resource_type":"payments","action":"confirmed"},{"id":"EV1","resource_type":"payments","action":"failed"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	count := func(ctx context.Context, expected int) {
		t.Helper()
		for label, query := range map[string]string{
			"event":   "SELECT count(*) FROM hookstride_data.events WHERE project_id=$1",
			"receipt": "SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1",
			"outbox":  "SELECT count(*) FROM hookstride_data.delivery_outbox o JOIN hookstride_data.events e ON o.event_id=e.id WHERE e.project_id=$1",
			"quota":   "SELECT COALESCE(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1",
		} {
			var value int
			if err := pool.QueryRow(ctx, query, tenant.project).Scan(&value); err != nil || value != expected {
				t.Fatalf("%s count=%d want=%d err=%v", label, value, expected, err)
			}
		}
	}
	if _, err := store.acceptInboundBatch(ctx, source, events); err == nil {
		t.Fatal("accepted a batch larger than the remaining quota")
	}
	count(ctx, 0)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET monthly_limit=2 WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	first, err := store.acceptInboundBatch(ctx, source, events)
	if err != nil || len(first) != 2 || first[0].Type != "payments.confirmed" || first[1].Type != "payments.failed" {
		t.Fatalf("batch acceptance did not retain response order: %v", err)
	}
	retry, err := store.acceptInboundBatch(ctx, source, []inboundMessage{events[1], events[0]})
	if err != nil || len(retry) != 2 || !retry[0].Duplicate || !retry[1].Duplicate ||
		retry[0].ID != first[1].ID || retry[1].ID != first[0].ID {
		t.Fatalf("out-of-order duplicate recharged the batch: %v", err)
	}
	count(ctx, 2)
	changed := events[0]
	changed.Fingerprint = [32]byte{1}
	if _, err := store.acceptInboundBatch(ctx, source, []inboundMessage{changed}); !errors.Is(err, errConflict) {
		t.Fatalf("same event key with a changed payload did not conflict: %v", err)
	}
	count(ctx, 2)
}

func goCardlessBatchFixture(n int) []byte {
	var body strings.Builder
	body.WriteString(`{"events":[`)
	for i := range n {
		if i > 0 {
			body.WriteByte(',')
		}
		fmt.Fprintf(&body, `{"id":"EV%d","resource_type":"payments","action":"confirmed"}`, i)
	}
	body.WriteString("]}")
	return []byte(body.String())
}

func TestGoCardlessDocumentedBatchSize(t *testing.T) {
	source := inboundSource{Provider: "gocardless"}
	for _, count := range []int{100, 101, 250} {
		events, err := parseInboundBatch(source, goCardlessBatchFixture(count))
		if err != nil || len(events) != count {
			t.Fatalf("GoCardless %d-event batch: got %d events (%v)", count, len(events), err)
		}
	}
	if _, err := parseInboundBatch(source, goCardlessBatchFixture(251)); err == nil {
		t.Fatal("accepted 251 GoCardless events")
	}
	if inboundBatchLimit("hubspot") != 100 || inboundBatchLimit("okta") != 100 {
		t.Fatal("GoCardless must not raise other providers' batch limits")
	}
}

func TestFullGoCardlessBatchCommitsAtomically(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	store := postgresStore{pool}
	tenant := seedTenant(t, ctx, pool, 249)
	source := inboundSource{
		ID: tenant.endpoints[1], Project: tenant.project, Provider: "gocardless",
		Routes: []inboundRoute{{Pattern: "*", Destination: tenant.endpoints[0]}},
	}
	want := maxGoCardlessInboundBatch
	messages, err := parseInboundBatch(source, goCardlessBatchFixture(want))
	if err != nil {
		t.Fatal(err)
	}
	counts := func(want int) {
		t.Helper()
		for _, q := range []string{
			"SELECT count(*) FROM hookstride_data.events WHERE project_id=$1",
			"SELECT count(*) FROM hookstride_data.inbound_receipts WHERE project_id=$1",
			"SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1",
			"SELECT COALESCE(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1",
		} {
			var got int
			if err := pool.QueryRow(ctx, q, tenant.project).Scan(&got); err != nil || got != want {
				t.Fatalf("batch durability counts: got %d, want %d, error %v (%s)", got, want, err, q)
			}
		}
	}
	if _, err := store.acceptInboundBatch(ctx, source, messages); err == nil {
		t.Fatal("accepted the batch with one insufficient quota unit")
	}
	counts(0)
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET monthly_limit=$1 WHERE id=$2", want, tenant.project); err != nil {
		t.Fatal(err)
	}
	first, err := store.acceptInboundBatch(ctx, source, messages)
	if err != nil || len(first) != want {
		t.Fatalf("full batch not accepted: %v", err)
	}
	retry, err := store.acceptInboundBatch(ctx, source, messages)
	if err != nil || len(retry) != want {
		t.Fatalf("full batch retry failed: %v", err)
	}
	for i, result := range retry {
		if !result.Duplicate || result.ID != first[i].ID {
			t.Fatalf("retry changed event %d", i)
		}
	}
	if _, err := store.acceptInboundBatch(ctx, source, append(messages, messages[0])); err == nil {
		t.Fatal("store exceeded the provider bound")
	}
	counts(want)
}
