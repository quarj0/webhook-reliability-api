package main

import (
	"time"
	"sync/atomic"
	"context"
	"crypto/sha256"
	"errors"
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
	handler := gate.wrap(admissionWriteScope, func(w http.ResponseWriter, r *http.Request) {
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
	gate := newProjectAdmission(1, 2, func(context.Context, [32]byte, string) (string, error) { return "", nil })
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
	a:=newProjectAdmission(4,32,func(ctx context.Context,key [32]byte,scope string)(string,error){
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
	go func(){_,err:=a.resolveShared(ctx,key,admissionWriteScope);done<-err}()
	select {case <-entered:case <-ctx.Done():t.Fatal("lookup never entered")}
	// A cancelled peer must not trigger a second database lookup or
	// cancel the active resolver.
	peer,stop:=context.WithCancel(ctx)
	stop()
	if _,err:=a.resolveShared(peer,key,admissionWriteScope);err==nil {t.Fatal("cancelled peer admitted")}
	if calls.Load()!=1 {t.Fatal("overlapping lookup was not coalesced")}
	close(release)
	if err:=<-done;err!=nil {t.Fatal(err)}
	if project,err:=a.resolveShared(ctx,key,admissionWriteScope);err!=nil || project!="fixture" || calls.Load()!=2 {t.Fatalf("completed authorization was cached: %s %v calls=%d",project,err,calls.Load())}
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

func TestProjectAdmissionReportsBusyStageWithoutChangingResponse(t *testing.T) {
	for _, stage := range []string{"auth_per_key", "auth_global", "project_slots", "writer_queue"} {
		t.Run(stage, func(t *testing.T) {
			gate := newProjectAdmission(1, 1, func(context.Context, [32]byte, string) (string, error) {
				return "fixture", nil
			})
			const key = "whrk_busy_fixture"
			switch stage {
			case "auth_per_key":
				gate.authPerKey = 1
				release := gate.acquireAuth(sha256.Sum256([]byte(key)))
				if release == nil {
					t.Fatal("could not occupy the authorization slot")
				}
				defer release()
			case "auth_global":
				gate.auth = make(chan struct{}, 1)
				release := gate.acquireAuth(sha256.Sum256([]byte("other-fixture")))
				if release == nil {
					t.Fatal("could not occupy the global authorization slot")
				}
				defer release()
			case "project_slots":
				release, _ := gate.acquire("other-fixture")
				if release == nil {
					t.Fatal("could not occupy the global project slot")
				}
				defer release()
			case "writer_queue":
				gate.fair = &fairWriter{capacity: 1}
				release := gate.fair.acquire(t.Context(), "other-fixture")
				if release == nil {
					t.Fatal("could not occupy the writer")
				}
				defer release()
			}
			stages := make(chan string, 1)
			gate.observeBusy = func(source string) { stages <- source }
			request := httptest.NewRequest(http.MethodPost, "/", nil)
			request.Header.Set("Authorization", "Bearer "+key)
			record := httptest.NewRecorder()
			gate.wrap(admissionWriteScope, func(http.ResponseWriter, *http.Request) {
				t.Fatal("request reached the API despite occupied admission")
			})(record, request)
			if record.Code != 503 || record.Header().Get("Retry-After") != "1" ||
				record.Body.String() != "{\"code\":\"SERVICE_BUSY\",\"detail\":\"intake is temporarily busy\"}\n" {
				t.Fatalf("unexpected response: %d %q", record.Code, record.Body.String())
			}
			select {
			case actual := <-stages:
				if stage != actual || len(stages) != 0 {
					t.Fatalf("expected exactly %s, got %s", stage, actual)
				}
			default:
				t.Fatal("no rejection stage recorded")
			}
		})
	}
}

func TestProjectAdmissionCandidateAuthWaitIsBounded(t *testing.T) {
	a:=newProjectAdmission(4,32,nil)
	a.auth = make(chan struct{}, 2)
	a.authPerKey = 1
	a.enableBoundedAuthWait(time.Second, 1, 1)
	ctx,cancel:=context.WithTimeout(t.Context(),2*time.Second)
	defer cancel()
	key,quiet:=[32]byte{1},[32]byte{2}
	first, _ := a.acquireAuthContext(ctx,key)
	if first==nil {t.Fatal("first auth unavailable")}
	defer first()
	peer,stop:=context.WithCancel(ctx)
	defer stop()
	done:=make(chan func(),1)
	go func(){release, _ := a.acquireAuthContext(peer,key); done<-release}()
	for {
		a.authQueue.mu.Lock()
		n:=len(a.authQueue.waiting)
		a.authQueue.mu.Unlock()
		if n==1 {break}
		select {case <-ctx.Done():t.Fatal("auth waiter did not queue");case <-time.After(time.Millisecond):}
	}
	if release, _ := a.acquireAuthContext(ctx,key);release!=nil {release();t.Fatal("per-key waiting bound exceeded")}
	if release, _ := a.acquireAuthContext(ctx,quiet);release==nil {t.Fatal("quiet key blocked by capped key")} else {release()}
	stop()
	if release:=<-done;release!=nil {release();t.Fatal("cancelled waiter admitted")}
	first()
	if release, _ := a.acquireAuthContext(ctx,key);release==nil {t.Fatal("slot leaked")} else {release()}
	a.authQueue.mu.Lock()
	defer a.authQueue.mu.Unlock()
	if a.authQueue.active!=0 || len(a.authQueue.waiting)!=0 || len(a.authQueue.projects)!=0 {t.Fatal("auth state leaked")}
}

func TestRuntimeAdmissionWaitBudget(t *testing.T) {
	if newRuntimeAdmission(postgresStore{}, false).authQueue != nil {
		t.Fatal("default admission must remain immediate")
	}
	a := newRuntimeAdmission(postgresStore{}, true)
	q := a.authQueue
	if q == nil || q.capacity != 8 || q.perProject != 2 || q.maxWaiting != 8 || q.maxWaitingPerProject != 4 || a.authWait != 250*time.Millisecond {
		t.Fatal("unexpected runtime authentication limits")
	}
	key := [32]byte{1}
	for range 2 {
		release, _ := a.acquireAuthContext(t.Context(), key)
		if release == nil {
			t.Fatal("missing active slot")
		}
		defer release()
	}
	if release, reason := a.acquireAuthContext(t.Context(), key); release != nil || reason != "auth_bounded_wait" {
		t.Fatal("saturated credential did not time out")
	}
	q.mu.Lock()
	defer q.mu.Unlock()
	if len(q.waiting) != 0 || q.active != 2 {
		t.Fatal("expired wait changed active budget or leaked queue state")
	}
}


func TestProjectAdmissionCoalescingIsScopeSpecific(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	entered := make(chan struct{})
	release := make(chan struct{})
	done := make(chan error, 1)
	gate := newProjectAdmission(4, 32, func(ctx context.Context, digest [32]byte, scope string) (string, error) {
		if scope == admissionReplayScope {
			return "", errAuthorization
		}
		close(entered)
		select {
		case <-release:
			return "owned-project", nil
		case <-ctx.Done():
			return "", ctx.Err()
		}
	})
	key := [32]byte{1}
	go func() {
		_, err := gate.resolveShared(ctx, key, admissionWriteScope)
		done <- err
	}()
	select {
	case <-entered:
	case <-ctx.Done():
		t.Fatal("write authorization did not start")
	}
	// A replay request must obtain its own denial while write auth is ongoing.
	_, err := gate.resolveShared(ctx, key, admissionReplayScope)
	close(release)
	if !errors.Is(err, errAuthorization) {
		t.Fatalf("replay shared write authorization: %v", err)
	}
	if err := <-done; err != nil {
		t.Fatalf("authorized write failed: %v", err)
	}
	if _, err := gate.resolveShared(ctx, key, "unknown"); !errors.Is(err, errAuthorization) {
		t.Fatalf("unmapped scope did not deny: %v", err)
	}
}

func TestDefaultRuntimeAdmissionProtectsQuietProjectWithoutFixedRate(t *testing.T) {
	gate := newDefaultRuntimeAdmission(postgresStore{})
	if gate.authQueue == nil || gate.localQueue == nil || gate.rate != nil || gate.fair != nil {
		t.Fatal("default must protect local auth/project capacity without a hard rate gate")
	}
	if gate.localQueue.capacity != 32 || gate.localQueue.perProject != 4 ||
		gate.localQueue.maxWaiting != 32 || gate.localQueue.maxWaitingPerProject != 8 ||
		gate.authQueue.capacity != 8 || gate.authQueue.maxWaiting != 8 ||
		gate.authQueue.maxWaitingPerProject != 4 {
		t.Fatal("runtime capacity and waiting bounds drifted from the validated profile")
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	var noisyReleases []func()
	for range gate.perProject {
		release := gate.localQueue.acquire(ctx, "noisy")
		if release == nil {
			t.Fatal("noisy project could not use its bounded capacity")
		}
		noisyReleases = append(noisyReleases, release)
	}
	defer func() {
		for _, release := range noisyReleases {
			release()
		}
	}()
	// A distinct credential belonging to the same canonical tenant cannot
	// evade the project cap; a different tenant is not blocked by that cap.
	blocked, stop := context.WithTimeout(ctx, 10*time.Millisecond)
	defer stop()
	if release := gate.localQueue.acquire(blocked, "noisy"); release != nil {
		release()
		t.Fatal("over-cap project obtained an additional write slot")
	}
	quiet := gate.localQueue.acquire(ctx, "quiet")
	if quiet == nil {
		t.Fatal("noisy project blocked a quiet project with spare global capacity")
	}
	quiet()
}

func TestQueuedProjectPressureStatus(t *testing.T) {
	a := newProjectAdmission(1, 1, nil)
	a.enableBoundedLocalWait()
	a.localWait = time.Millisecond
	defer a.localQueue.acquire(context.Background(), "one")()
	for project, want := range map[string]int{"one": 429, "two": 503} {
		w := httptest.NewRecorder()
		if a.enter(w, httptest.NewRequest("POST", "/", nil), project) != nil || w.Code != want || w.Header().Get("Retry-After") != "1" {
			t.Fatalf("%s: %d %v", project, w.Code, w.Header())
		}
	}
}
