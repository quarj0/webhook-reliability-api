package main

import (
	"context"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestProjectTokenBucketGroupedPartialGrant(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	tenant:=seedTenant(t,ctx,pool,20)
	other:=seedTenant(t,ctx,pool,20)
	store:=postgresStore{pool}
	g:=newGroupedProjectRate(store,time.Minute,4)
	var count atomic.Int32
	var wg sync.WaitGroup
	for range 16 {
		wg.Go(func(){
			ok,err:=g.take(ctx,tenant.project)
			if err!=nil {t.Error(err)}
			if ok {count.Add(1)}
		})
	}
	wg.Wait()
	if got:=count.Load();got!=4 {t.Fatalf("granted %d, expected 4",got)}
	if ok,err:=store.takeProjectToken(ctx,tenant.project,time.Minute,4);err!=nil || ok {t.Fatalf("mixed single/grouped limiter exceeded shared bucket: %v",err)}
	if ok,err:=g.take(ctx,other.project);err!=nil || !ok {t.Fatalf("other project blocked: %v",err)}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.project_request_buckets SET next_at=clock_timestamp()+interval '2 minutes 30 seconds' WHERE project_id=$1::uuid",tenant.project);err!=nil {t.Fatal(err)}
	var granted int
	if err:=pool.QueryRow(ctx,"SELECT hookstride_data.take_project_tokens($1::uuid,$2::interval,4,8)",tenant.project,time.Minute).Scan(&granted);err!=nil || granted!=1 {t.Fatalf("partial refill grant=%d err=%v",granted,err)}
	cancelled,cancel:=context.WithCancel(ctx)
	cancel()
	if ok,err:=g.take(cancelled,other.project);err==nil || ok {t.Fatal("cancelled request consumed rate admission")}
}

func TestProjectTokenBucketShortDeadlineUnderDatabaseLock(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	tenant:=seedTenant(t,ctx,pool,20)
	store:=postgresStore{pool}
	group:=newGroupedProjectRate(store,10*time.Millisecond,100)
	if ok,err:=group.take(ctx,tenant.project);err!=nil || !ok {t.Fatalf("initial rate reservation: %v",err)}
	tx,err:=pool.Begin(ctx)
	if err!=nil {t.Fatal(err)}
	defer tx.Rollback(ctx)
	if _,err:=tx.Exec(ctx,"SELECT 1 FROM hookstride_data.project_request_buckets WHERE project_id=$1::uuid FOR UPDATE",tenant.project);err!=nil {t.Fatal(err)}
	limiters:=map[string]func(context.Context,string)(bool,error){"group":group.take,"pipeline":newPipelineProjectRate(store,10*time.Millisecond,100).take}
	for name,take:=range limiters {
		t.Run(name,func(t *testing.T){
			short,cancel:=context.WithTimeout(ctx,100*time.Millisecond)
			defer cancel()
			began:=time.Now()
			ok,err:=take(short,tenant.project)
			elapsed:=time.Since(began)
			if ok || err==nil {t.Fatalf("locked short reservation unexpectedly admitted: %v",err)}
			if elapsed>=750*time.Millisecond {t.Fatalf("short reservation waited for background one-second batch: %s",elapsed)}
		})
	}
	if err:=tx.Rollback(ctx);err!=nil {t.Fatal(err)}
	if ok,err:=group.take(ctx,tenant.project);err!=nil || !ok {t.Fatalf("rate limiter did not recover: %v",err)}
}
