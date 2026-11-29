package main

import (
	"context"
	"errors"
	"net/http"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
)

type projectAdmission struct {
	mu sync.Mutex
	active map[string]int
	total int
	perProject, capacity int
	auth chan struct{}
	authActive map[[32]byte]int
	resolving map[[32]byte]*projectResolution
	authPerKey int
	authQueue *fairWriter
	authWait time.Duration
	writerWait time.Duration
	resolve func(context.Context, [32]byte) (string, error)
	fair *fairWriter
	localQueue *fairWriter
	localWait time.Duration
	rate func(context.Context, string) (bool, error)
	rateRetryAfter string
	observe func(string,time.Duration)
	rateBeforeWriter bool
	rateWait time.Duration
}

func newProjectAdmission(perProject, capacity int, resolve func(context.Context, [32]byte) (string, error)) *projectAdmission {
	return &projectAdmission{
		active: make(map[string]int), perProject: perProject, capacity: capacity,
		auth: make(chan struct{}, 8), authActive: make(map[[32]byte]int), authPerKey: 2, writerWait: 100*time.Millisecond, resolve: resolve,
	}
}

// Keep only active projects in memory. No wait queue and no quota changes
// occur when admission fails. The database still authorizes every write.
func (a *projectAdmission) acquire(project string) (func(), int) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.active[project] >= a.perProject {
		return nil, http.StatusTooManyRequests
	}
	if a.total >= a.capacity {
		return nil, http.StatusServiceUnavailable
	}
	a.active[project]++
	a.total++
	return sync.OnceFunc(func() {
		a.mu.Lock()
		defer a.mu.Unlock()
		a.active[project]--
		a.total--
		if a.active[project] == 0 {
			delete(a.active, project)
		}
	}), 0
}

func admissionRejected(w http.ResponseWriter, status int) {
	w.Header().Set("Retry-After", "1")
	code, detail := "SERVICE_BUSY", "intake is temporarily busy"
	if status == http.StatusTooManyRequests {
		code, detail = "PROJECT_CONCURRENCY_LIMIT", "too many concurrent project requests"
	}
	writeJSON(w, status, map[string]string{"code": code, "detail": detail})
}

func (a *projectAdmission) wrap(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		digest, ok := keyDigest(r)
		if !ok {
			writeStoreError(w, errAuthorization)
			return
		}
		authRelease := a.acquireAuthContext(r.Context(),digest)
		if authRelease == nil {
			if a.observe!=nil {a.observe("rejected auth slots",0)}
			admissionRejected(w, http.StatusServiceUnavailable)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		began:=time.Now()
		project, err := a.resolveShared(ctx, digest)
		if a.observe!=nil {a.observe("authorization",time.Since(began))}
		cancel()
		authRelease()
		if err != nil {
			writeStoreError(w, err)
			return
		}
		release := a.enter(w, r, project)
		if release == nil {
			return
		}
		defer release()
		next(w, r)
	}
}

func (s postgresStore) resolveAdmissionProject(ctx context.Context, digest [32]byte) (string, error) {
	var project string
	err := s.db.QueryRow(ctx, `
		SELECT p.id::text FROM hookstride_data.api_keys k
		JOIN hookstride_data.projects p ON p.id=k.project_id
		WHERE k.digest=$1 AND p.active AND k.revoked_at IS NULL
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())`, digest[:]).Scan(&project)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", errAuthorization
	}
	return project, err
}

func (a *projectAdmission) enter(w http.ResponseWriter, r *http.Request, project string) func() {
	var local func()
	status := http.StatusServiceUnavailable
	if a.localQueue != nil {
		ctx,cancel:=context.WithTimeout(r.Context(),a.localWait)
		local=a.localQueue.acquire(ctx,project)
		cancel()
	} else { local,status=a.acquire(project) }
	if local == nil {
		if a.observe!=nil {a.observe("rejected local slots",0)}
		admissionRejected(w, status)
		return nil
	}
	// Rate reservations do not need to occupy scarce writer-admission
	// slots. This mode still holds a bounded local project slot.
	if a.rateBeforeWriter && !a.reserveRate(w,r,project) {local();return nil}
	var writer func()
	if a.fair != nil {
		ctx,cancel:=context.WithTimeout(r.Context(),a.writerWait)
		began:=time.Now()
		writer=a.fair.acquire(ctx,project)
		if a.observe!=nil {a.observe("writer admission",time.Since(began))}
		cancel()
		if writer==nil {if a.observe!=nil {a.observe("rejected writer slots",0)};local();admissionRejected(w,http.StatusServiceUnavailable);return nil}
	}
	release:=sync.OnceFunc(func(){if writer!=nil {writer()};local()})
	if !a.rateBeforeWriter && !a.reserveRate(w,r,project) {release();return nil}
	return release
}

 // Limit unauthenticated lookup concurrency per credential as well as globally.
 // Only live lookups occupy map entries; arbitrary invalid keys cannot grow
 // state without bound. Project identity is still resolved by the database.
func (a *projectAdmission) acquireAuth(digest [32]byte) func() {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.authActive[digest] >= a.authPerKey {
		return nil
	}
	select {
	case a.auth <- struct{}{}:
	default:
		return nil
	}
	a.authActive[digest]++
	return sync.OnceFunc(func() {
		a.mu.Lock()
		defer a.mu.Unlock()
		a.authActive[digest]--
		if a.authActive[digest] == 0 {
			delete(a.authActive,digest)
		}
		<-a.auth
	})
}

type projectResolution struct {
	done chan struct{}
	project string
	err error
}

// Only coalesce overlapping lookups. Never cache authorization across
// requests after the database lookup completes. All writes reauthorize in
// their transaction. The existing bounded auth slots bound this map.
func (a *projectAdmission) resolveShared(ctx context.Context, digest [32]byte) (string,error) {
	a.mu.Lock()
	if pending := a.resolving[digest]; pending != nil {
		a.mu.Unlock()
		select {
		case <-pending.done:
			return pending.project,pending.err
		case <-ctx.Done():
			return "",ctx.Err()
		}
	}
	if a.resolving == nil {
		a.resolving = make(map[[32]byte]*projectResolution)
	}
	pending:=&projectResolution{done:make(chan struct{})}
	a.resolving[digest]=pending
	a.mu.Unlock()
	// A caller disconnect must not cancel authorization for its peers.
	lookup,cancel:=context.WithTimeout(context.WithoutCancel(ctx),time.Second)
	pending.project,pending.err=a.resolve(lookup,digest)
	cancel()
	a.mu.Lock()
	delete(a.resolving,digest)
	close(pending.done)
	a.mu.Unlock()
	if err:=ctx.Err();err!=nil {return "",err}
	return pending.project,pending.err
}

// Shared admission can absorb short scheduling stalls without permitting a
// single project to occupy the entire pending queue. Local-only mode retains
// its existing immediate rejection behavior. Never acknowledge queued work.
func (a *projectAdmission) enableBoundedLocalWait() {
	a.localQueue=&fairWriter{capacity:a.capacity,perProject:a.perProject,maxWaiting:32,maxWaitingPerProject:8}
	a.localWait=500*time.Millisecond
}

func (a *projectAdmission) reserveRate(w http.ResponseWriter,r *http.Request,project string) bool {
	if a.rate==nil {return true}
	began:=time.Now()
	if a.observe!=nil {defer func(){a.observe("shared rate reservation",time.Since(began))}()}
	ctx,cancel:=context.WithTimeout(r.Context(),time.Second)
	defer cancel()
	deadline:=began.Add(a.rateWait)
	for attempt:=0;;attempt++ {
		callCtx:=ctx
		stop:=func(){}
		if attempt>0 {
			if !time.Now().Before(deadline) {break}
			callCtx,stop=context.WithDeadline(ctx,deadline)
		}
		allowed,err:=a.rate(callCtx,project)
		expired:=callCtx.Err()
		stop()
		if err!=nil {writeStoreError(w,err);return false}
		if expired!=nil {writeStoreError(w,expired);return false}
		if allowed {return true}
		// Only retry a definitive denial. The retry must finish within
		// the original refill deadline, not a fresh one-second budget.
		if a.rateWait<=0 || time.Until(deadline)<20*time.Millisecond {break}
		timer:=time.NewTimer(20*time.Millisecond)
		select {
		case <-ctx.Done():timer.Stop();writeStoreError(w,ctx.Err());return false
		case <-timer.C:
		}
	}
	retry:=a.rateRetryAfter
	if retry=="" {retry="60"}
	w.Header().Set("Retry-After",retry)
	writeJSON(w,http.StatusTooManyRequests,map[string]string{"code":"PROJECT_RATE_LIMIT","detail":"project request rate exceeded"})
	return false
}

 // Candidate authentication waiting is bounded globally and per credential.
 // No credential is trusted until the resolver and transaction authorize it.
func (a *projectAdmission) acquireAuthContext(ctx context.Context,digest [32]byte) func() {
	if a.authQueue==nil {return a.acquireAuth(digest)}
	wait,cancel:=context.WithTimeout(ctx,a.authWait)
	defer cancel()
	started:=time.Now()
	release:=a.authQueue.acquire(wait,string(digest[:]))
	if a.observe!=nil {a.observe("auth admission wait",time.Since(started))}
	return release
}
