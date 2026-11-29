package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"sync"
	"testing"
)

func TestWorkspaceIntakeGrantAcrossSiblingProjects(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	a:=seedTenant(t,ctx,pool,100)
	b:=seedTenant(t,ctx,pool,100)
	other:=seedTenant(t,ctx,pool,100)
	var workspace string
	if err:=pool.QueryRow(ctx,"SELECT gen_random_uuid()::text").Scan(&workspace);err!=nil {t.Fatal(err)}
	if _,err:=pool.Exec(ctx,`INSERT INTO hookstride_data.workspace_intake_grants(workspace_id,month,allocated,expires_at)
	VALUES($1::uuid,date_trunc('month',now() AT TIME ZONE 'UTC')::date,11,clock_timestamp()+interval '1 hour')`,workspace);err!=nil {t.Fatal(err)}
	for _,tenant:=range []testTenant{a,b} {
		if _,err:=pool.Exec(ctx,"INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)",tenant.project,workspace);err!=nil {t.Fatal(err)}
	}
	store:=postgresStore{pool}
	input:=func(tenant testTenant,k string) acceptance {
		return acceptance{Key:k,Scope:tenant.endpoints[0],WithDetail:true,
			Fingerprint:sha256.Sum256([]byte(k)),Deliveries:[]delivery{{tenant.endpoints[0],"fixture.created",json.RawMessage(`{}`)}}}
	}
	// Start with a grouped transaction and verify its exact accounting.
	writer:=newGroupedIntake(store)
	calls:=[]*intakeCall{}
	for i:=range 2 {calls=append(calls,&intakeCall{ctx:ctx,input:input(a,fmt.Sprintf("group-%d",i)),done:make(chan intakeResult,1)})}
	writer.commitOutbound(outboundRoute{sha256.Sum256([]byte(a.key)),a.endpoints[0]},calls)
	for _,c:=range calls {if result:=<-c.done;result.err!=nil || result.duplicate || len(result.events)!=1 {t.Fatalf("group failed: %+v",result)}}
	// Independent projects compete for the nine remaining units.
	type answer struct {tenant testTenant; input acceptance; result []event; err error}
	results:=make(chan answer,40)
	var group sync.WaitGroup
	for _,tenant:=range []testTenant{a,b} {
		for i:=range 20 {
			group.Go(func(){
				in:=input(tenant,fmt.Sprintf("shared-%d",i))
				// Exercise the generic transaction path as well as single SQL.
				in.WithDetail=i%2==0
				ev,_,err:=store.accept(ctx,sha256.Sum256([]byte(tenant.key)),in)
				results<-answer{tenant,in,ev,err}
			})
		}
	}
	group.Wait()
	close(results)
	accepted,rejected:=0,0
	for r:=range results {
		if errors.Is(r.err,errQuota) {rejected++;continue}
		if r.err!=nil || len(r.result)!=1 {t.Fatalf("unexpected acceptance: %v",r.err)}
		accepted++
		ev,dup,err:=store.accept(ctx,sha256.Sum256([]byte(r.tenant.key)),r.input)
		if err!=nil || !dup || ev[0].ID!=r.result[0].ID {t.Fatalf("duplicate charged or changed ID: %v",err)}
	}
	if accepted!=9 || rejected!=31 {t.Fatalf("shared budget accepted=%d rejected=%d",accepted,rejected)}
	// A separate workspace/legacy pilot is not charged against this grant.
	if ev,_,err:=store.accept(ctx,sha256.Sum256([]byte(other.key)),input(other,"independent"));err!=nil || len(ev)!=1 {t.Fatalf("unrelated project: %v",err)}
	var consumed,usage,events,queued,receipts int
	err:=pool.QueryRow(ctx,`
	SELECT (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1::uuid),
	       (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id IN ($2::uuid,$3::uuid)),
	       (SELECT count(*) FROM hookstride_data.events WHERE project_id IN ($2::uuid,$3::uuid)),
	       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project IN ($2::uuid,$3::uuid)),
	       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id IN ($2::uuid,$3::uuid))`,workspace,a.project,b.project).Scan(&consumed,&usage,&events,&queued,&receipts)
	if err!=nil || consumed!=11 || usage!=11 || events!=11 || queued!=11 || receipts!=11 {t.Fatalf("grant reconciliation %d/%d/%d/%d/%d err=%v",consumed,usage,events,queued,receipts,err)}
	// Expire the grant while unused reserved units remain. New acceptance
	// fails closed, without consuming credit or creating an outbox entry.
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.workspace_intake_grants SET allocated=20,expires_at=clock_timestamp()-interval '1 second' WHERE workspace_id=$1::uuid",workspace);err!=nil {t.Fatal(err)}
	if ev,_,err:=store.accept(ctx,sha256.Sum256([]byte(a.key)),input(a,"expired"));err==nil || len(ev)!=0 {t.Fatal("expired workspace grant accepted")}
	if err:=pool.QueryRow(ctx,"SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1::uuid",workspace).Scan(&consumed);err!=nil || consumed!=11 {t.Fatalf("expired grant consumed=%d err=%v",consumed,err)}
}

func TestWorkspaceIntakeGrantMissingFailsClosed(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	tenant := seedTenant(t, ctx, pool, 100)
	// A bound project must not silently fall back to its individual allowance
	// when the authoritative grant for this period is absent.
	if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.workspace_intake_projects
		(project_id, workspace_id) VALUES ($1::uuid, gen_random_uuid())`, tenant.project); err != nil {
		t.Fatal(err)
	}
	store := postgresStore{pool}
	digest := sha256.Sum256([]byte(tenant.key))
	input := func(key string, detail bool) acceptance {
		return acceptance{
			Key: key, Scope: tenant.endpoints[0], WithDetail: detail,
			Fingerprint: sha256.Sum256([]byte(key)),
			Deliveries: []delivery{{tenant.endpoints[0], "fixture.created", json.RawMessage(`{}`)}},
		}
	}
	for _, detail := range []bool{true, false} {
		ev, duplicate, err := store.accept(ctx, digest, input(fmt.Sprintf("missing-%t", detail), detail))
		if err == nil || duplicate || len(ev) != 0 {
			t.Fatalf("missing grant accepted: detail=%t duplicate=%t events=%d err=%v", detail, duplicate, len(ev), err)
		}
	}
	writer := newGroupedIntake(store)
	calls := make([]*intakeCall, 0, 2)
	for i := range 2 {
		calls = append(calls, &intakeCall{
			ctx: ctx, input: input(fmt.Sprintf("missing-group-%d", i), true),
			done: make(chan intakeResult, 1),
		})
	}
	writer.commitOutbound(outboundRoute{digest, tenant.endpoints[0]}, calls)
	for _, call := range calls {
		if result := <-call.done; result.err == nil || result.duplicate || len(result.events) != 0 {
			t.Fatalf("missing grant accepted grouped intake: %+v", result)
		}
	}
	var usage, events, queued, receipts int
	err := pool.QueryRow(ctx, `
		SELECT (SELECT coalesce(sum(accepted),0) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$1::uuid)`,
		tenant.project).Scan(&usage, &events, &queued, &receipts)
	if err != nil || usage != 0 || events != 0 || queued != 0 || receipts != 0 {
		t.Fatalf("missing grant left durable effects: %d/%d/%d/%d err=%v", usage, events, queued, receipts, err)
	}
}

func TestWorkspaceIntakeGrantPartialGroupedFallback(t *testing.T) {
	for _, atomic := range []bool{false, true} {
		t.Run(fmt.Sprintf("atomic=%t", atomic), func(t *testing.T) {
			ctx, pool := deliveryTestDatabase(t)
			tenant := seedTenant(t, ctx, pool, 100)
			var workspace string
			if err := pool.QueryRow(ctx, "SELECT gen_random_uuid()::text").Scan(&workspace); err != nil { t.Fatal(err) }
			if _, err := pool.Exec(ctx, `INSERT INTO hookstride_data.workspace_intake_grants
				(workspace_id, month, allocated, expires_at)
				VALUES ($1::uuid, date_trunc('month', now() AT TIME ZONE 'UTC')::date, 1, clock_timestamp()+interval '1 hour')`, workspace); err != nil { t.Fatal(err) }
			if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) VALUES($1::uuid,$2::uuid)", tenant.project, workspace); err != nil { t.Fatal(err) }
			writer := newGroupedIntake(postgresStore{pool})
			writer.atomicOutbound = atomic
			digest := sha256.Sum256([]byte(tenant.key))
			calls := make([]*intakeCall, 0, 2)
			for i := range 2 {
				key := fmt.Sprintf("partial-%d", i)
				calls = append(calls, &intakeCall{ctx: ctx, done: make(chan intakeResult, 1),
					input: acceptance{Key: key, Scope: tenant.endpoints[0], WithDetail: true,
						Fingerprint: sha256.Sum256([]byte(key)),
						Deliveries: []delivery{{tenant.endpoints[0], "fixture.created", json.RawMessage(`{}`)}}}})
			}
			writer.commitOutbound(outboundRoute{digest, tenant.endpoints[0]}, calls)
			first, second := <-calls[0].done, <-calls[1].done
			if first.err != nil || first.duplicate || len(first.events) != 1 || !errors.Is(second.err, errQuota) || len(second.events) != 0 {
				t.Fatalf("group did not adjudicate remaining shared credit independently: %+v / %+v", first, second)
			}
			var consumed, usage, events, queued, receipts int
			err := pool.QueryRow(ctx, `
				SELECT (SELECT consumed FROM hookstride_data.workspace_intake_grants WHERE workspace_id=$1::uuid),
				       (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$2::uuid),
				       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$2::uuid),
				       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$2::uuid),
				       (SELECT count(*) FROM hookstride_data.acceptance_receipts WHERE project_id=$2::uuid)`, workspace, tenant.project).Scan(&consumed,&usage,&events,&queued,&receipts)
			if err != nil || consumed != 1 || usage != 1 || events != 1 || queued != 1 || receipts != 1 {
				t.Fatalf("partial group reconciliation %d/%d/%d/%d/%d err=%v", consumed,usage,events,queued,receipts,err)
			}
		})
	}
}
