package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"testing"
)

func TestSharedCommitPreservesReceiptsAndPartialQuota(t *testing.T) {
	checkSharedCommitReceipts(t,false)
}

func TestProjectAdmissionAtomicOutboundReceiptsAndQuota(t *testing.T) {
	checkSharedCommitReceipts(t,true)
}

func checkSharedCommitReceipts(t *testing.T,atomic bool) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 2)
	key := sha256.Sum256([]byte(tenant.key))
	writer := newGroupedIntake(postgresStore{pool})
	writer.atomicOutbound=atomic
	newCall := func(id string) *intakeCall {
		return &intakeCall{
			ctx: ctx, done: make(chan intakeResult, 1),
			input: acceptance{Key: id, Scope: tenant.endpoints[0], WithDetail: true,
				Fingerprint: sha256.Sum256([]byte("same body")),
				Deliveries:  []delivery{{tenant.endpoints[0], "example.sent", json.RawMessage(`{}`)}}},
		}
	}
	first, duplicate := newCall("one"), newCall("one")
	writer.commitOutbound(outboundRoute{key, tenant.endpoints[0]}, []*intakeCall{first, duplicate})
	a, b := <-first.done, <-duplicate.done
	if a.err != nil || b.err != nil || a.duplicate || !b.duplicate || a.events[0].ID != b.events[0].ID {
		t.Fatalf("shared receipt results: %+v, %+v", a, b)
	}
	second, over := newCall("two"), newCall("three")
	writer.commitOutbound(outboundRoute{key, tenant.endpoints[0]}, []*intakeCall{second, over})
	if result := <-second.done; result.err != nil || result.duplicate {
		t.Fatalf("last available credit: %+v", result)
	}
	if result := <-over.done; !errors.Is(result.err, errQuota) {
		t.Fatalf("exhausted quota: %+v", result)
	}
	var accepted, queued, receipts int
	err := pool.QueryRow(ctx, `SELECT
		(SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
		(SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
		(SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)`, tenant.project).Scan(&accepted, &queued, &receipts)
	if err != nil || accepted != 2 || queued != 2 || receipts != 2 {
		t.Fatalf("charged=%d queued=%d receipts=%d error=%v", accepted, queued, receipts, err)
	}
}

func TestSharedCommitIsolatesInvalidPostgresJSON(t *testing.T) {
	checkSharedCommitInvalidJSON(t,false)
}

func TestProjectAdmissionAtomicOutboundInvalidJSON(t *testing.T) {
	checkSharedCommitInvalidJSON(t,true)
}

func checkSharedCommitInvalidJSON(t *testing.T,atomic bool) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 1)
	writer := newGroupedIntake(postgresStore{pool})
	writer.atomicOutbound=atomic
	calls := make([]*intakeCall, 0, 2)
	for _, payload := range []string{`{"value":"\u0000"}`, `{"value":"ok"}`} {
		calls = append(calls, &intakeCall{
			ctx: ctx, done: make(chan intakeResult, 1),
			input: acceptance{WithDetail: true, Deliveries: []delivery{
				{tenant.endpoints[0], "example.sent", json.RawMessage(payload)},
			}},
		})
	}
	writer.commitOutbound(outboundRoute{sha256.Sum256([]byte(tenant.key)), tenant.endpoints[0]}, calls)
	if invalid := <-calls[0].done; invalid.err == nil {
		t.Fatal("invalid PostgreSQL JSON was accepted")
	}
	if valid := <-calls[1].done; valid.err != nil || len(valid.events) != 1 {
		t.Fatalf("independent valid request: %+v", valid)
	}
}

func TestProjectAdmissionAtomicOutboundSuccessfulGroup(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	tenant:=seedTenant(t,ctx,pool,2)
	other:=seedTenant(t,ctx,pool,2)
	key:=sha256.Sum256([]byte(tenant.key))
	digest:=sha256.Sum256([]byte("fixture"))
	store:=postgresStore{pool}
	args:=[]any{key[:],tenant.endpoints[0],[]string{"first","second"},[][]byte{digest[:],digest[:]},[]string{"fixture.created","fixture.created"},[]string{"{}","{}"}}
	records,err:=store.atomicOutboundGroup(ctx,2,args...)
	if err!=nil || len(records)!=2 || records[0].id==records[1].id {t.Fatalf("atomic group: records=%v err=%v",records,err)}
	// Verify ordering, visibility from a new query, and exact metering.
	for i,id:=range []string{"first","second"} {
		var got string
		if err:=pool.QueryRow(ctx,"SELECT result->0->>'id' FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid AND idempotency_key=$2",tenant.project,id).Scan(&got);err!=nil || got!=records[i].id {t.Fatalf("receipt mismatch: %v",err)}
	}
	args[1]=other.endpoints[0]
	if _,err:=store.atomicOutboundGroup(ctx,2,args...);!errors.Is(err,errRetrySeparately) {t.Fatalf("cross-project destination: %v",err)}
	var accepted,events,queued,foreign int
	err=pool.QueryRow(ctx,`
		SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$2::uuid)
	`,tenant.project,other.project).Scan(&accepted,&events,&queued,&foreign)
	if err!=nil || accepted!=2 || events!=2 || queued!=2 || foreign!=0 {t.Fatalf("atomic accounting: %d %d %d %d %v",accepted,events,queued,foreign,err)}
}
