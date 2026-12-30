package main

import (
	"errors"
	"testing"
)

func TestManagedGroupQuotaReplayAndConfigRotation(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 2)
	managed := seedManagedLoadSources(t, ctx, pool, tenant)
	source, ok, err := managed.get(ctx, tenant.endpoints[0])
	if err != nil || !ok {
		t.Fatalf("managed fixture: found=%t error=%v", ok, err)
	}
	writer := newGroupedIntake(postgresStore{pool})
	route := managedRoute{source.Project, source.ID, string(source.snapshot), tenant.endpoints[0]}
	call := func(body string) *inboundCall {
		t.Helper()
		msg, err := parseInbound(source, []byte(body))
		if err != nil {
			t.Fatal(err)
		}
		return &inboundCall{ctx, source, msg, make(chan inboundReply, 1)}
	}
	first := call(`{"id":"first","type":"sale"}`)
	second := call(`{"id":"second","type":"sale"}`)
	writer.commitInbound(route, []*inboundCall{first, second})
	a, b := <-first.done, <-second.done
	if a.err != nil || b.err != nil || a.result.ID == b.result.ID || a.result.Routed != 1 || b.result.Routed != 1 {
		t.Fatalf("accepted group: %+v %+v", a, b)
	}
	duplicate := call(`{"id":"second","type":"sale"}`)
	conflict := call(`{"id":"first","type":"different"}`)
	over := call(`{"id":"third","type":"sale"}`)
	writer.commitInbound(route, []*inboundCall{duplicate, conflict, over})
	if dup := <-duplicate.done; dup.err != nil || !dup.result.Duplicate || dup.result.ID != b.result.ID {
		t.Fatalf("replayed receipt: %+v", dup)
	}
	if resp := <-conflict.done; !errors.Is(resp.err, errConflict) {
		t.Fatalf("changed payload: %+v", resp)
	}
	if resp := <-over.done; !errors.Is(resp.err, errQuota) {
		t.Fatalf("excess quota: %+v", resp)
	}
	assertRevoked := func() {
		t.Helper()
		writer.commitInbound(route, []*inboundCall{duplicate, over})
		for _, c := range []*inboundCall{duplicate, over} {
			if resp := <-c.done; !errors.Is(resp.err, errDestination) {
				t.Fatalf("revoked config: %+v", resp)
			}
		}
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at=NULL WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	assertRevoked()
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.projects SET config_expires_at=now()+interval '1 hour' WHERE id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "UPDATE hookstride_data.inbound_source_configs SET config='rotated'::bytea WHERE project_id=$1", tenant.project); err != nil {
		t.Fatal(err)
	}
	assertRevoked()
	var charged, associated int
	err = pool.QueryRow(ctx, `SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1),
		(SELECT count(*) FROM hookstride_data.inbound_receipts r JOIN hookstride_data.events e
		   ON e.project_id=r.project_id AND e.source_id=r.source_id AND e.idempotency_key='inbound:'||r.id
		 JOIN hookstride_data.delivery_outbox o ON o.event_id=e.id WHERE r.project_id=$1)`, tenant.project).Scan(&charged, &associated)
	if err != nil || charged != 2 || associated != 2 {
		t.Fatalf("charged=%d linked receipts/events/jobs=%d error=%v", charged, associated, err)
	}
}
