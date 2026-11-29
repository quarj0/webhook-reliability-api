package main

import (
	"time"
	"sync/atomic"
	"context"
	"errors"
	"crypto/sha256"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestProjectAdmissionSharesCapacityAcrossKeys(t *testing.T) {
	ctx, pool := deliveryTestDatabase(t)
	owner := seedTenant(t, ctx, pool, 10)
	quiet := seedTenant(t, ctx, pool, 10)
	otherKey := "whrk_other_" + owner.project
	digest := sha256.Sum256([]byte(otherKey))
	if _, err := pool.Exec(ctx, "INSERT INTO hookstride_data.api_keys(digest,project_id) VALUES($1,$2::uuid)", digest[:], owner.project); err != nil {
		t.Fatal(err)
	}
	gate := newProjectAdmission(2, 3, (postgresStore{pool}).resolveAdmissionProject)
	entered := make(chan struct{})
	release := make(chan struct{})
	done := make(chan int, 2)
	handler := gate.wrap(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Fixture-Hold") == "1" {
			entered <- struct{}{}
			<-release
		}
		w.WriteHeader(201)
	})
	send := func(key string, hold bool) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, "/", nil)
		req.Header.Set("Authorization", "Bearer "+key)
		if hold {
			req.Header.Set("X-Fixture-Hold", "1")
		}
		w := httptest.NewRecorder()
		handler(w, req)
		return w
	}
	defer close(release)
	for _, key := range []string{owner.key, otherKey} {
		go func() { done <- send(key, true).Code }()
		select {
		case <-entered:
		case <-ctx.Done():
			t.Fatal("held request never entered")
		}
	}
	if w := send(owner.key, false); w.Code != 429 || w.Header().Get("Retry-After") != "1" {
		t.Fatalf("noisy project was not throttled: %d", w.Code)
	}
	if w := send(quiet.key, false); w.Code != 201 {
		t.Fatalf("quiet project was blocked: %d", w.Code)
	}
	if w := send("whrk_invalid", false); w.Code != 401 {
		t.Fatalf("invalid credential reached handler: %d", w.Code)
	}
	for range 2 {
		release <- struct{}{}
		if code := <-done; code != 201 {
			t.Fatal(code)
		}
	}
	if w := send(otherKey, false); w.Code != 201 {
		t.Fatal("capacity was not released")
	}
	if len(gate.active) != 0 || gate.total != 0 {
		t.Fatal("admission state leaked")
	}
}

func TestProjectAdmissionGlobalOverload(t *testing.T) {
	gate := newProjectAdmission(1, 2, func(context.Context, [32]byte) (string, error) { return "", nil })
	a, _ := gate.acquire("a")
	b, _ := gate.acquire("b")
	if a == nil || b == nil {
		t.Fatal("initial admission failed")
	}
	defer b()
	if release, code := gate.acquire("a"); release != nil || code != 429 {
		t.Fatalf("project cap: %d", code)
	}
	if release, code := gate.acquire("c"); release != nil || code != 503 {
		t.Fatalf("global cap: %d", code)
	}
	a()
	a()
	c, _ := gate.acquire("c")
	if c == nil {
		t.Fatal("released slot not available")
	}
	c()
}

func TestProjectAdmissionAuthLookupIsolation(t *testing.T) {
	gate := newProjectAdmission(4,32,nil)
	noisy := sha256.Sum256([]byte("noisy"))
	quiet := sha256.Sum256([]byte("quiet"))
	first,second := gate.acquireAuth(noisy),gate.acquireAuth(noisy)
	if first==nil || second==nil {t.Fatal("initial lookup slots unavailable")}
	defer first()
	defer second()
	if gate.acquireAuth(noisy)!=nil {t.Fatal("credential monopolized authorization capacity")}
	other:=gate.acquireAuth(quiet)
	if other==nil {t.Fatal("quiet credential blocked")}
	other()
	first()
	second()
	if len(gate.authActive)!=0 || len(gate.auth)!=0 {t.Fatal("lookup slot leaked")}
}

func TestProjectAdmissionCoalescesLiveAuthorizationOnly(t *testing.T) {
	ctx,cancel:=context.WithTimeout(t.Context(),2*time.Second)
	defer cancel()
	var calls atomic.Int32
	entered,release:=make(chan struct{}),make(chan struct{})
	a:=newProjectAdmission(4,32,func(ctx context.Context,key [32]byte)(string,error){
		if calls.Add(1)==1 {
			close(entered)
			select {
			case <-release:
			case <-ctx.Done(): return "",ctx.Err()
			}
		}
		return "fixture",nil
	})
	key:=[32]byte{1}
	done:=make(chan error,1)
	go func(){_,err:=a.resolveShared(ctx,key);done<-err}()
	select {case <-entered:case <-ctx.Done():t.Fatal("lookup never entered")}
	// A cancelled peer must not trigger a second database lookup or
	// cancel the active resolver.
	peer,stop:=context.WithCancel(ctx)
	stop()
	if _,err:=a.resolveShared(peer,key);err==nil {t.Fatal("cancelled peer admitted")}
	if calls.Load()!=1 {t.Fatal("overlapping lookup was not coalesced")}
	close(release)
	if err:=<-done;err!=nil {t.Fatal(err)}
	if project,err:=a.resolveShared(ctx,key);err!=nil || project!="fixture" || calls.Load()!=2 {t.Fatalf("completed authorization was cached: %s %v calls=%d",project,err,calls.Load())}
	a.mu.Lock()
	defer a.mu.Unlock()
	if len(a.resolving)!=0 {t.Fatal("lookup state leaked")}
}

func TestProjectAdmissionBoundedLocalWait(t *testing.T) {
	ctx,cancel:=context.WithTimeout(t.Context(),2*time.Second)
	defer cancel()
	a:=newProjectAdmission(1,2,nil)
	a.enableBoundedLocalWait()
	q:=a.localQueue
	q.maxWaiting=1 // A full queue must not consume unused active capacity.
	q.maxWaitingPerProject=1
	first:=q.acquire(ctx,"noisy")
	if first==nil {t.Fatal("initial slot unavailable")}
	defer first()
	waiting:=make(chan func(),1)
	go func(){waiting<-q.acquire(ctx,"noisy")}()
	deadline:=time.Now().Add(time.Second)
	for {
		q.mu.Lock(); n:=len(q.waiting); q.mu.Unlock()
		if n==1 {break}
		if time.Now().After(deadline){t.Fatal("request did not queue")}
		time.Sleep(time.Millisecond)
	}
	if extra:=q.acquire(ctx,"noisy");extra!=nil { extra();t.Fatal("per-project waiting bound not enforced") }
	quiet:=q.acquire(ctx,"quiet")
	if quiet==nil {t.Fatal("capped noisy project blocked quiet project")}
	quiet()
	first()
	select {case release:=<-waiting:if release==nil {t.Fatal("queued request lost")};release();case <-ctx.Done():t.Fatal("queued request did not progress")}
	q.mu.Lock();defer q.mu.Unlock()
	if q.active!=0 || len(q.waiting)!=0 || len(q.projects)!=0 {t.Fatal("admission queue leaked state")}
}

func TestProjectAdmissionEarlyRateReservation(t *testing.T) {
	a:=newProjectAdmission(2,4,nil)
	a.fair=&fairWriter{capacity:1,maxWaiting:4}
	a.rateBeforeWriter=true
	a.rateWait=250*time.Millisecond
	var calls int
	a.rate=func(ctx context.Context,project string)(bool,error){
		a.fair.mu.Lock();active:=a.fair.active;a.fair.mu.Unlock()
		if active!=0 {t.Error("rate reservation occupied writer slot")}
		calls++
		return calls==2,nil
	}
	req:=httptest.NewRequest(http.MethodPost,"/",nil)
	w:=httptest.NewRecorder()
	release:=a.enter(w,req,"project")
	if release==nil || calls!=2 {t.Fatalf("definitive denial did not recover: calls=%d status=%d",calls,w.Code)}
	release()
	if a.total!=0 || a.fair.active!=0 {t.Fatal("admission slot leaked")}
	calls=0
	a.rate=func(context.Context,string)(bool,error){calls++;return false,errors.New("uncertain database result")}
	w=httptest.NewRecorder()
	if release:=a.enter(w,req,"project");release!=nil || calls!=1 || w.Code!=503 {t.Fatalf("ambiguous rate result retried or accepted: calls=%d status=%d",calls,w.Code)}
	if a.total!=0 || a.fair.active!=0 {t.Fatal("failed rate reservation leaked admission")}
}

func TestProjectAdmissionRefillRetryDeadline(t *testing.T) {
	a:=newProjectAdmission(2,4,nil)
	a.rateBeforeWriter=true
	a.rateWait=250*time.Millisecond
	var calls int
	var firstStarted time.Time
	a.rate=func(ctx context.Context,project string)(bool,error){
		calls++
		if calls==1 {
			firstStarted=time.Now()
			return false,nil
		}
		deadline,ok:=ctx.Deadline()
		if !ok || deadline.After(firstStarted.Add(a.rateWait)) {t.Error("retry exceeded original refill deadline")}
		<-ctx.Done()
		return false,ctx.Err()
	}
	w:=httptest.NewRecorder()
	req:=httptest.NewRequest(http.MethodPost,"/",nil)
	if release:=a.enter(w,req,"fixture");release!=nil {release();t.Fatal("expired retry admitted")}
	if calls!=2 || w.Code!=503 || a.total!=0 {t.Fatalf("retry result calls=%d status=%d active=%d",calls,w.Code,a.total)}
}

func TestProjectAdmissionCandidateAuthWaitIsBounded(t *testing.T) {
	a:=newProjectAdmission(4,32,nil)
	a.authQueue=&fairWriter{capacity:2,perProject:1,maxWaiting:1,maxWaitingPerProject:1}
	a.authWait=time.Second
	ctx,cancel:=context.WithTimeout(t.Context(),2*time.Second)
	defer cancel()
	key,quiet:=[32]byte{1},[32]byte{2}
	first:=a.acquireAuthContext(ctx,key)
	if first==nil {t.Fatal("first auth unavailable")}
	defer first()
	peer,stop:=context.WithCancel(ctx)
	defer stop()
	done:=make(chan func(),1)
	go func(){done<-a.acquireAuthContext(peer,key)}()
	for {
		a.authQueue.mu.Lock()
		n:=len(a.authQueue.waiting)
		a.authQueue.mu.Unlock()
		if n==1 {break}
		select {case <-ctx.Done():t.Fatal("auth waiter did not queue");case <-time.After(time.Millisecond):}
	}
	if release:=a.acquireAuthContext(ctx,key);release!=nil {release();t.Fatal("per-key waiting bound exceeded")}
	if release:=a.acquireAuthContext(ctx,quiet);release==nil {t.Fatal("quiet key blocked by capped key")} else {release()}
	stop()
	if release:=<-done;release!=nil {release();t.Fatal("cancelled waiter admitted")}
	first()
	if release:=a.acquireAuthContext(ctx,key);release==nil {t.Fatal("slot leaked")} else {release()}
	a.authQueue.mu.Lock()
	defer a.authQueue.mu.Unlock()
	if a.authQueue.active!=0 || len(a.authQueue.waiting)!=0 || len(a.authQueue.projects)!=0 {t.Fatal("auth state leaked")}
}
