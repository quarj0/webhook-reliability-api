package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"sync"
	"sync/atomic"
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

func TestDestinationAdaptivePermitCompetingWorkers(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	store:=postgresStore{pool}
	slow:=seedTenant(t,ctx,pool,10)
	fast:=seedTenant(t,ctx,pool,10)
	slowIDs:=make([]string,3)
	for i:=range slowIDs {slowIDs[i]=seedDelivery(t,ctx,store,slow)}
	fastID:=seedDelivery(t,ctx,store,fast)
	stalled:=make(chan struct{},2)
	release:=make(chan struct{})
	unblock:=sync.OnceFunc(func(){close(release)})
	var slowCalls,active,peak atomic.Int32
	receiver:=httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		_,_ = io.Copy(io.Discard,r.Body)
		if r.URL.Path=="/slow" {
			now:=active.Add(1)
			defer active.Add(-1)
			for old:=peak.Load();now>old;old=peak.Load(){if peak.CompareAndSwap(old,now){break}}
			if slowCalls.Add(1)<=2 {
				stalled<-struct{}{}
				select {case <-release:case <-r.Context().Done():return}
				w.Header().Set("Retry-After","60")
				w.WriteHeader(http.StatusTooManyRequests)
				return
			}
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	defer receiver.Close()
	defer unblock()
	slowWorker:=deliveryWorker{store:store,target:deliveryTarget{
		scope: destinationScope{slow.project,slow.endpoints[0]},url: receiver.URL+"/slow",secret: []byte("fixture-slow"),
	},client:receiver.Client(),adaptiveDestination:true}
	fastWorker:=deliveryWorker{store:store,target:deliveryTarget{
		scope: destinationScope{fast.project,fast.endpoints[0]},url: receiver.URL+"/fast",secret: []byte("fixture-fast"),
	},client:receiver.Client(),adaptiveDestination:true}
	done:=make(chan error,2)
	for range 2 {
		go func(){
			worked,err:=slowWorker.runOne(ctx)
			if !worked && err==nil {t.Error("expected a slow claim")}
			done<-err
		}()
	}
	for range 2 {
		select {case <-stalled:case <-ctx.Done():t.Fatal("competing workers did not dispatch")}
	}
	// Both permits are held. The third job must remain queued while an
	// unrelated destination can continue to make durable progress.
	runClaim(t,ctx,slowWorker,false)
	runClaim(t,ctx,fastWorker,true)
	checkAttempt(t,ctx,pool,fastID,1,204,"delivered","delivered")
	unblock()
	for range 2 {
		select {case err:=<-done:if err!=nil {t.Fatal(err)};case <-ctx.Done():t.Fatal("worker did not finish")}
	}
	if peak.Load()!=2 || slowCalls.Load()!=2 {t.Fatalf("initial receiver peak=%d calls=%d",peak.Load(),slowCalls.Load())}
	runClaim(t,ctx,slowWorker,false)
	var cap int
	if err:=pool.QueryRow(ctx,"SELECT concurrency FROM hookstride_data.destination_dispatch_limits WHERE project_id=$1::uuid AND destination_id=$2::uuid",slow.project,slow.endpoints[0]).Scan(&cap);err!=nil || cap!=1 {t.Fatalf("capacity after 429=%d %v",cap,err)}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_dispatch_limits SET blocked_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid",slow.project);err!=nil {t.Fatal(err)}
	for _,id:=range slowIDs {makeDue(t,ctx,pool,id)}
	for range slowIDs {runClaim(t,ctx,slowWorker,true)}
	runClaim(t,ctx,slowWorker,false)
	for _,id:=range slowIDs {waitForStatus(t,ctx,pool,id,"delivered")}
	var usage,attempts,queued,permits int
	err:=pool.QueryRow(ctx,`
		SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.destination_permits WHERE project_id=$1::uuid)`,slow.project).Scan(&usage,&attempts,&queued,&permits)
	if err!=nil || usage!=3 || attempts!=5 || queued!=0 || permits!=0 || slowCalls.Load()!=5 {t.Fatalf("reconciliation usage=%d attempts=%d queued=%d permits=%d calls=%d err=%v",usage,attempts,queued,permits,slowCalls.Load(),err)}
	t.Log("two competing workers obeyed shared permits; healthy destination progressed during stalled receiver; all three events recovered with exact accounting")
}
