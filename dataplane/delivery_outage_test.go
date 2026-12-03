package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// The fixture accelerates time using a three-day-old event cohort and
// advances scheduled deadlines. Real HTTP, claims, circuits, permits,
// commits, retention and quota are exercised; no wall-clock multi-day wait.
func TestDeliveryExtendedOutageBacklogRecovery(t *testing.T) {
	checkExtendedOutageBacklog(t,48)
}

func TestDeliveryExtendedOutageStress(t *testing.T) {
	if os.Getenv("HOOKSTRIDE_OUTAGE_STRESS")!="1" {t.Skip("explicit isolated outage stress opt-in required")}
	checkExtendedOutageBacklog(t,512)
}

func checkExtendedOutageBacklog(t *testing.T,backlog int) {
	t.Helper()
	_,pool:=deliveryTestDatabase(t)
	ctx,cancel:=context.WithTimeout(t.Context(),90*time.Second)
	defer cancel()
	store:=postgresStore{pool}
	owner:=seedTenant(t,ctx,pool,backlog)
	other:=seedTenant(t,ctx,pool,12)
	ids:=make([]string,backlog)
	known:=map[string]bool{}
	for i:=range ids {ids[i]=seedDelivery(t,ctx,store,owner);known[ids[i]]=true}
	healthy:=seedDelivery(t,ctx,store,other)
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.events SET created_at=clock_timestamp()-interval '3 days' WHERE project_id=$1::uuid",owner.project);err!=nil {t.Fatal(err)}
	var online atomic.Bool
	var mu sync.Mutex
	seen:=map[string]int{}
	var active,peak atomic.Int32
	receiver:=httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		id:=r.Header.Get("X-Webhook-Id")
		if r.URL.Path=="/healthy" {
			verifyReceiverSignature(t,r,"healthy-secret",healthy,other.endpoints[0])
			w.WriteHeader(204);return
		}
		if !known[id] {t.Error("unexpected or foreign delivery identity");w.WriteHeader(400);return}
		verifyReceiverSignature(t,r,"outage-secret",id,owner.endpoints[0])
		if !online.Load() {w.WriteHeader(503);return}
		n:=active.Add(1)
		defer active.Add(-1)
		for old:=peak.Load();n>old;old=peak.Load(){if peak.CompareAndSwap(old,n){break}}
		mu.Lock();seen[id]++;mu.Unlock()
		time.Sleep(5*time.Millisecond)
		w.WriteHeader(204)
	}))
	defer receiver.Close()
	worker:=deliveryWorker{store:store,target:deliveryTarget{scope: destinationScope{owner.project,owner.endpoints[0]},url: receiver.URL+"/outage",secret: []byte("outage-secret")},client:receiver.Client(),circuit:true,adaptiveDestination:true,extendedRecovery:true}
	fast:=deliveryWorker{store:store,target:deliveryTarget{scope: destinationScope{other.project,other.endpoints[0]},url: receiver.URL+"/healthy",secret: []byte("healthy-secret")},client:receiver.Client(),circuit:true,adaptiveDestination:true,extendedRecovery:true}
	advance:=func() {
		t.Helper()
		if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_dispatch_limits SET blocked_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid",owner.project);err!=nil {t.Fatal(err)}
		if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_circuits SET open_until=clock_timestamp()-interval '1 second' WHERE project_id=$1::uuid AND open_until IS NOT NULL",owner.project);err!=nil {t.Fatal(err)}
	}
	// Exhaust the old retry budget on one event. Hold the rest until
	// recovery so they cannot accidentally be selected as probe events.
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.delivery_outbox SET available_at=clock_timestamp()+interval '1 day' WHERE scope_project=$1::uuid AND event_id<>$2::uuid",owner.project,ids[0]);err!=nil {t.Fatal(err)}
	for i:=1;i<=9;i++ {
		advance()
		makeDue(t,ctx,pool,ids[0])
		runClaim(t,ctx,worker,true)
		checkAttempt(t,ctx,pool,ids[0],i,503,"retry","pending")
	}
	runClaim(t,ctx,worker,false)
	runClaim(t,ctx,fast,true)
	checkAttempt(t,ctx,pool,healthy,1,204,"delivered","delivered")
	// The event cohort is older than the configured history window, but
	// a retention sweep must never discard pending work.
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.projects SET log_retention_days=1 WHERE id=$1::uuid",owner.project);err!=nil {t.Fatal(err)}
	if _,_,err:=pruneDeliveryHistory(ctx,pool,owner.project);err!=nil {t.Fatal(err)}
	var pending int
	if err:=pool.QueryRow(ctx,"SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid",owner.project).Scan(&pending);err!=nil || pending!=backlog {t.Fatalf("outage lost backlog=%d err=%v",pending,err)}
	online.Store(true)
	advance()
	for _,id:=range ids {makeDue(t,ctx,pool,id)}
	// Recreate the worker from durable state; eight competing slots must
	// obey shared permits and the single half-open probe.
	runCtx,stop:=context.WithCancel(ctx)
	stopped:=make(chan struct{})
	go func(){defer close(stopped);worker.run(runCtx,8)}()
	defer func(){stop();<-stopped}()
	for _,id:=range ids {waitForStatus(t,ctx,pool,id,"delivered")}
	stop()
	<-stopped
	mu.Lock()
	for _,id:=range ids {if seen[id]!=1 {t.Errorf("unexpected successful deliveries for %s: %d",id,seen[id])}}
	mu.Unlock()
	if peak.Load()>8 || peak.Load()<1 {t.Fatalf("receiver concurrency exceeded bound: %d",peak.Load())}
	var usage,events,queued,attempts,permits int
	err:=pool.QueryRow(ctx,`
		SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.events WHERE project_id=$1::uuid AND status='delivered'),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.delivery_attempts a JOIN hookstride_data.events e ON e.id=a.event_id WHERE e.project_id=$1::uuid),
		       (SELECT count(*) FROM hookstride_data.destination_permits WHERE project_id=$1::uuid)`,owner.project).Scan(&usage,&events,&queued,&attempts,&permits)
	if err!=nil || usage!=backlog || events!=backlog || queued!=0 || attempts!=backlog+9 || permits!=0 {t.Fatalf("outage reconciliation usage=%d events=%d queue=%d attempts=%d permits=%d err=%v",usage,events,queued,attempts,permits,err)}
	t.Logf("recovered %d aged events automatically after nine temporary failures; unrelated project delivered during outage; exact usage=%d attempts=%d peak receiver concurrency=%d",events,usage,attempts,peak.Load())
}

func TestDeliveryExtendedOutagePauseAndExpiry(t *testing.T) {
	ctx,pool:=deliveryTestDatabase(t)
	store:=postgresStore{pool}
	paused:=seedTenant(t,ctx,pool,10)
	expired:=seedTenant(t,ctx,pool,10)
	pauseID:=seedDelivery(t,ctx,store,paused)
	expiredID:=seedDelivery(t,ctx,store,expired)
	var online atomic.Bool
	var pausedCalls,expiredCalls atomic.Int32
	receiver:=httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
		if r.URL.Path=="/paused" {
			verifyReceiverSignature(t,r,"pause-secret",pauseID,paused.endpoints[0])
			pausedCalls.Add(1)
		} else {
			verifyReceiverSignature(t,r,"expiry-secret",expiredID,expired.endpoints[0])
			expiredCalls.Add(1)
		}
		if online.Load() {w.WriteHeader(204)} else {w.WriteHeader(503)}
	}))
	defer receiver.Close()
	pauseWorker:=deliveryWorker{store:store,target:deliveryTarget{scope: destinationScope{paused.project,paused.endpoints[0]},url: receiver.URL+"/paused",secret: []byte("pause-secret")},client:receiver.Client(),circuit:true,adaptiveDestination:true,extendedRecovery:true}
	expiryWorker:=deliveryWorker{store:store,target:deliveryTarget{scope: destinationScope{expired.project,expired.endpoints[0]},url: receiver.URL+"/expired",secret: []byte("expiry-secret")},client:receiver.Client(),circuit:true,adaptiveDestination:true,extendedRecovery:true}
	// An event accepted over seven days ago fails its next temporary
	// receiver attempt; it must not be silently replayed or purged.
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.events SET created_at=clock_timestamp()-interval '8 days' WHERE id=$1::uuid",expiredID);err!=nil {t.Fatal(err)}
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.projects SET log_retention_days=1 WHERE id=$1::uuid",expired.project);err!=nil {t.Fatal(err)}
	runClaim(t,ctx,expiryWorker,true)
	checkAttempt(t,ctx,pool,expiredID,1,503,"failed","failed")
	runClaim(t,ctx,pauseWorker,true)
	checkAttempt(t,ctx,pool,pauseID,1,503,"retry","pending")
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destinations SET active=false WHERE project_id=$1::uuid AND id=$2::uuid",paused.project,paused.endpoints[0]);err!=nil {t.Fatal(err)}
	online.Store(true)
	makeDue(t,ctx,pool,pauseID)
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destination_dispatch_limits SET blocked_until=clock_timestamp()-interval '1 second' WHERE project_id IN ($1::uuid,$2::uuid)",paused.project,expired.project);err!=nil {t.Fatal(err)}
	runClaim(t,ctx,pauseWorker,false)
	runClaim(t,ctx,expiryWorker,false)
	if pausedCalls.Load()!=1 || expiredCalls.Load()!=1 {t.Fatal("automatic recovery bypassed pause or terminal failure")}
	if _,_,err:=pruneDeliveryHistory(ctx,pool,expired.project);err!=nil {t.Fatal(err)}
	checkAttempt(t,ctx,pool,expiredID,1,503,"failed","failed")
	if _,err:=pool.Exec(ctx,"UPDATE hookstride_data.destinations SET active=true WHERE project_id=$1::uuid AND id=$2::uuid",paused.project,paused.endpoints[0]);err!=nil {t.Fatal(err)}
	runClaim(t,ctx,pauseWorker,true)
	checkAttempt(t,ctx,pool,pauseID,2,204,"delivered","delivered")
	runClaim(t,ctx,pauseWorker,false)
	runClaim(t,ctx,expiryWorker,false)
	var accepted,events,queued int
	err:=pool.QueryRow(ctx,`
		SELECT (SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id IN ($1::uuid,$2::uuid)),
		       (SELECT count(*) FROM hookstride_data.events WHERE project_id IN ($1::uuid,$2::uuid)),
		       (SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project IN ($1::uuid,$2::uuid))`,paused.project,expired.project).Scan(&accepted,&events,&queued)
	if err!=nil || accepted!=2 || events!=2 || queued!=0 || pausedCalls.Load()!=2 || expiredCalls.Load()!=1 {t.Fatalf("pause/expiry reconciliation: usage=%d events=%d queued=%d err=%v",accepted,events,queued,err)}
}
