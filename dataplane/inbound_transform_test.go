package main

import (
	"crypto/sha256"
	"encoding/json"
	"testing"
)

func TestInboundTransformProjectionAndIsolation(t *testing.T) {
	first := "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
	second := "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
	source := inboundSource{Provider: "custom", Routes: []inboundRoute{
		{Pattern: "order.*", Destination: first},
		{Pattern: "order.*", Destination: second},
	}, Transforms: map[string][]payloadField{
		first: {{From: "id", To: "order_id"}, {From: "data", To: "order"}, {From: "missing", To: "optional"}, {From: "nullable", To: "nullable"}},
	}}
	body := []byte(`{"type":"order.paid","id":"evt-1","data":{"amount":1200,"paid":true},"nullable":null,"private":"omit"}`)
	msg, err := parseInbound(source, body)
	if err != nil || len(msg.Destinations) != 2 {
		t.Fatalf("parse: %+v %v", msg, err)
	}
	if got := string(msg.payloadFor(first)); got != `{"nullable":null,"order":{"amount":1200,"paid":true},"order_id":"evt-1"}` {
		t.Fatalf("unexpected projection: %s", got)
	}
	if string(msg.payloadFor(second)) != string(body) || msg.Fingerprint != sha256.Sum256(body) || msg.Key != "evt-1" {
		t.Fatal("projection modified another destination or the provider receipt")
	}
}

func TestInboundTransformInvalidConfiguration(t *testing.T) {
	id := "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
	source := inboundSource{Routes: []inboundRoute{{Pattern: "*", Destination: id}}}
	for _, fields := range [][]payloadField{
		nil,
		{{From: "", To: "x"}},
		{{From: "a", To: "x"}, {From: "b", To: "x"}},
		{{From: "a", To: "x"}, {From: "a", To: "y"}},
		make([]payloadField, 33),
	} {
		source.Transforms = map[string][]payloadField{id: fields}
		if validInboundTransforms(source) {
			t.Fatalf("invalid configuration accepted: %+v", fields)
		}
	}
	source.Transforms = map[string][]payloadField{"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb": {{From: "a", To: "x"}}}
	if validInboundTransforms(source) {
		t.Fatal("transformation for an unrouted destination accepted")
	}
}

func TestInboundTransformDurableAcceptance(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 5)
	first, second := tenant.endpoints[0], tenant.endpoints[1]
	source := inboundSource{ID: tenant.project, Project: tenant.project, Provider: "custom", Routes: []inboundRoute{
		{Pattern: "order.*", Destination: first},
		{Pattern: "order.*", Destination: second},
	}, Transforms: map[string][]payloadField{
		first: {{From: "id", To: "order_id"}},
	}}
	body := []byte(`{"type":"order.paid","id":"evt-2","private":"omit"}`)
	msg, err := parseInbound(source, body)
	if err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	result, err := store.acceptInbound(ctx, source, msg)
	if err != nil || result.Duplicate || result.Routed != 2 {
		t.Fatalf("intake: %+v %v", result, err)
	}
	// Change the transformation after acceptance. A provider retry must not
	// change existing queued payloads or create additional deliveries.
	source.Transforms[first] = []payloadField{{From: "private", To: "changed"}}
	msg, err = parseInbound(source, body)
	if err != nil {
		t.Fatal(err)
	}
	retry, err := store.acceptInbound(ctx, source, msg)
	if err != nil || !retry.Duplicate || retry.ID != result.ID {
		t.Fatalf("duplicate: %+v %v", retry, err)
	}
	rows, err := pool.Query(ctx, `
		SELECT e.destination_id::text, e.payload
		FROM hookstride_data.events e
		JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id
		WHERE e.project_id=$1::uuid`, tenant.project)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	count := 0
	for rows.Next() {
		var id string
		var raw []byte
		if err := rows.Scan(&id, &raw); err != nil {
			t.Fatal(err)
		}
		var actual map[string]json.RawMessage
		if err := json.Unmarshal(raw, &actual); err != nil {
			t.Fatal(err)
		}
		switch id {
		case first:
			if len(actual) != 1 || string(actual["order_id"]) != `"evt-2"` {
				t.Fatalf("projection not persisted: %s", raw)
			}
		case second:
			if len(actual) != 3 || string(actual["private"]) != `"omit"` {
				t.Fatalf("untransformed payload changed: %s", raw)
			}
		default:
			t.Fatal("unexpected destination")
		}
		count++
	}
	if rows.Err() != nil || count != 2 {
		t.Fatalf("expected two queued payloads: %d %v", count, rows.Err())
	}
}
