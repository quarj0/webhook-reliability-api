package main

import (
	"testing"
	"time"
)

func TestDestinationAdaptivePermitRecovery(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	s:=postgresStore{pool}
	tenant:=seedTenant(t,ctx,pool,50)
	other:=seedTenant(t,ctx,pool,5)
	scope:=destinationScope{tenant.project,tenant.endpoints[0]}
	claim:=func()*deliveryJob {
		t.Helper()
		seedDelivery(t,ctx,s,tenant)
		job,err:=s.claimDeliveryWithAdaptiveLimits(ctx,scope,deliveryLease,false,true,true)
		if err!=nil || job==nil {t.Fatalf("claim: %v",err)}
		ok,err:=s.acquireAdaptivePermit(ctx,tenant.project,*job)
		if err!=nil || !ok {t.Fatalf("permit: %v",err)}
		return job
	}
	finish:=func(job *deliveryJob,status int,delay time.Duration) {
		t.Helper()
		outcome:="delivered"
		if status>=400 {outcome="failed"}
		latency:=int64(1000)
		ok,err:=s.finishDelivery(ctx,*job,deliveryResult{outcome:outcome,status:&status,receiverResponseUS:&latency,receiverRetryAfter:delay,adaptivePermit:true})
		if err!=nil || !ok {t.Fatalf("finish: %v",err)}
	}
	check:=func(want int) {
		t.Helper()
		var capacity int
		err:=pool.QueryRow(ctx,"SELECT concurrency FROM hookstride_data.destination_dispatch_limits WHERE project_id=$1::uuid AND destination_id=$2::uuid",scope.project,scope.destination).Scan(&capacity)
		if err!=nil || capacity!=want {t.Fatalf("capacity=%d want=%d err=%v",capacity,want,err)}
	}
	for range 16 {finish(claim(),204,0)}
	check(3)
	old:=claim()
	failed:=claim()
	finish(failed,429,10*time.Second)
	check(1)
	finish(old,204,0)
	var successes int
	if err:=pool.QueryRow(ctx,"SELECT successes FROM hookstride_data.destination_dispatch_limits WHERE project_id=$1::uuid",tenant.project).Scan(&successes);err!=nil || successes!=0 {t.Fatalf("old success advanced recovery: %d %v",successes,err)}
	seedDelivery(t,ctx,s,tenant)
	if job,err:=s.claimDeliveryWithAdaptiveLimits(ctx,scope,deliveryLease,false,true,true);err!=nil || job!=nil {t.Fatalf("blocked destination claimed: %v",err)}
	seedDelivery(t,ctx,s,other)
	foreign,err:=s.claimDeliveryWithAdaptiveLimits(ctx,destinationScope{other.project,other.endpoints[0]},deliveryLease,false,true,true)
	if err!=nil || foreign==nil {t.Fatalf("unrelated destination blocked: %v",err)}
	if ok,err:=s.acquireAdaptivePermit(ctx,other.project,*foreign);err!=nil || !ok {t.Fatalf("other permit: %v",err)}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_dispatch_limits SET blocked_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid",tenant.project);err!=nil {t.Fatal(err)}
	job,err:=s.claimDeliveryWithAdaptiveLimits(ctx,scope,deliveryLease,false,true,true)
	if err!=nil || job==nil {t.Fatalf("recovery claim: %v",err)}
	if ok,err:=s.acquireAdaptivePermit(ctx,tenant.project,*job);err!=nil || !ok {t.Fatalf("recovery permit: %v",err)}
	finish(job,204,0)
	check(1)
}
