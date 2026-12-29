package main

import (
	"context"
	"errors"
	"net/http"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	admissionWriteScope = "events:write"
	admissionReplayScope = "events:replay"
	// Bulk validates for fenced fixtures only. Legacy NULL grants preserve
	// existing bulk behavior but single replay does not imply bulk replay.
	admissionBulkReplayScope = "events:bulk-replay"
	admissionDestinationTestScope = "destinations:test"
)

type projectAdmission struct {
	mu sync.Mutex
	active map[string]int
	total int
	perProject, capacity int
	auth chan struct{}
	authActive map[[32]byte]int
	resolving map[projectResolutionKey]*projectResolution
	authPerKey int
	authQueue *fairWriter
	authWait time.Duration
	writerWait time.Duration
	resolve func(context.Context, [32]byte, string) (string, error)
	fair *fairWriter
	localQueue *fairWriter
	localWait time.Duration
	rate func(context.Context, string) (bool, error)
	rateRetryAfter string
	eventRate func(context.Context, string, int) (int, error)
	observeBusy func(string) // Optional internal fixture instrumentation; never exposed over HTTP.
}

func newProjectAdmission(perProject, capacity int, resolve func(context.Context, [32]byte, string) (string, error)) *projectAdmission {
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

func (a *projectAdmission) reject(w http.ResponseWriter, status int, stage string) {
	class := intakeOther503
	switch stage {
	case "auth_per_key":
		class = intakeAuthPerKey
	case "auth_global":
		class = intakeAuthGlobal
	case "auth_bounded_wait":
		class = intakeAuthWait
	case "project_slots":
		class = intakeProjectBusy
		if status == http.StatusTooManyRequests {
			class = intakeProjectConcurrency
		}
	case "writer_queue":
		class = intakeWriterQueue
	}
	markIntakeRejection(w, class)
	if status == http.StatusServiceUnavailable && a.observeBusy != nil {
		a.observeBusy(stage)
	}
	admissionRejected(w, status)
}

func (a *projectAdmission) wrap(scope string, next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		digest, ok := keyDigest(r)
		if !ok {
			writeStoreError(w, errAuthorization)
			return
		}
		authRelease, stage := a.acquireAuthContext(r.Context(), digest)
		if authRelease == nil {
			a.reject(w, http.StatusServiceUnavailable, stage)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		project, err := a.resolveShared(ctx, digest, scope)
		cancel()
		authRelease()
		if err != nil {
			markIntakeRejection(w, intakeAuthUnconfirmed)
			writeStoreError(w, err)
			return
		}
		release := a.enter(w, r, project)
		if release == nil {
			return
		}
		defer release()
		if scope == admissionWriteScope && a.eventRate != nil {
			r = r.WithContext(context.WithValue(r.Context(), eventRateKey{}, eventBudget{project, a.eventRate}))
		}
		next(w, r)
	}
}

func (s postgresStore) resolveAdmissionProject(ctx context.Context, digest [32]byte, scope string) (string, error) {
	if scope != admissionWriteScope && scope != admissionReplayScope &&
		scope != admissionBulkReplayScope && scope != admissionDestinationTestScope {
		return "", errAuthorization
	}
	var project string
	err := s.db.QueryRow(ctx, `
		SELECT p.id::text FROM hookstride_data.api_keys k
		JOIN hookstride_data.projects p ON p.id=k.project_id
		WHERE k.digest=$1 AND p.active AND k.revoked_at IS NULL
		  AND hookstride_data.key_scope_allowed(k.scopes, $2::text)
		  AND ($2::text <> 'destinations:test' OR k.scopes IS NOT NULL)
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())`, digest[:], scope).Scan(&project)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", errAuthorization
	}
	return project, err
}

func (a *projectAdmission) enter(w http.ResponseWriter, r *http.Request, project string) func() {
	var local func()
	status := http.StatusServiceUnavailable
	if a.localQueue != nil {
		ctx, cancel := context.WithTimeout(r.Context(), a.localWait)
		local = a.localQueue.acquire(ctx, project)
		if local == nil {
			q := a.localQueue
			q.mu.Lock()
			if slot := q.projects[project]; slot != nil && q.perProject > 0 && slot.active >= q.perProject {
				status = http.StatusTooManyRequests
			}
			q.mu.Unlock()
		}
		cancel()
	} else {
		local, status = a.acquire(project)
	}
	if local == nil {
		a.reject(w, status, "project_slots")
		return nil
	}
	var writer func()
	if a.fair != nil {
		ctx, cancel := context.WithTimeout(r.Context(), a.writerWait)
		writer = a.fair.acquire(ctx, project)
		cancel()
		if writer == nil {
			local()
			a.reject(w, http.StatusServiceUnavailable, "writer_queue")
			return nil
		}
	}
	release := sync.OnceFunc(func() {
		if writer != nil {
			writer()
		}
		local()
	})
	if a.rate != nil {
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		allowed, err := a.rate(ctx, project)
		cancel()
		if err != nil {
			release()
			markIntakeRejection(w, intakeRateUnconfirmed)
			writeStoreError(w, err)
			return nil
		}
		if !allowed {
			release()
			markIntakeRejection(w, intakeRateLimit)
			retry := a.rateRetryAfter
			if retry == "" {
				retry = "60"
			}
			w.Header().Set("Retry-After", retry)
			writeJSON(w, http.StatusTooManyRequests, map[string]string{
				"code": "PROJECT_RATE_LIMIT", "detail": "project request rate exceeded",
			})
			return nil
		}
	}
	return release
}

 // Limit unauthenticated lookup concurrency per credential as well as globally.
 // Only live lookups occupy map entries; arbitrary invalid keys cannot grow
 // state without bound. Project identity is still resolved by the database.
func (a *projectAdmission) acquireAuth(digest [32]byte) func() {
	release, _ := a.acquireAuthWithReason(digest)
	return release
}

// Classify under the same mutex as admission, without exposing credentials.
func (a *projectAdmission) acquireAuthWithReason(digest [32]byte) (func(), string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.authActive[digest] >= a.authPerKey {
		return nil, "auth_per_key"
	}
	select {
	case a.auth <- struct{}{}:
	default:
		return nil, "auth_global"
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
	}), ""
}

// Coalescing is operation-specific. A successful write authorization must never
// satisfy a simultaneous replay request (or vice versa) for the same digest.
type projectResolutionKey struct {
	digest [32]byte
	scope string
}

type projectResolution struct {
	done chan struct{}
	project string
	err error
}

// Only coalesce overlapping lookups. Never cache authorization across
// requests after the database lookup completes. All writes reauthorize in
// their transaction. The existing bounded auth slots bound this map.
func (a *projectAdmission) resolveShared(ctx context.Context, digest [32]byte, scope string) (string,error) {
	if scope != admissionWriteScope && scope != admissionReplayScope &&
		scope != admissionBulkReplayScope && scope != admissionDestinationTestScope {
		return "", errAuthorization
	}
	key := projectResolutionKey{digest: digest, scope: scope}
	a.mu.Lock()
	if pending := a.resolving[key]; pending != nil {
		a.mu.Unlock()
		select {
		case <-pending.done:
			return pending.project,pending.err
		case <-ctx.Done():
			return "",ctx.Err()
		}
	}
	if a.resolving == nil {
		a.resolving = make(map[projectResolutionKey]*projectResolution)
	}
	pending:=&projectResolution{done:make(chan struct{})}
	a.resolving[key]=pending
	a.mu.Unlock()
	// A caller disconnect must not cancel authorization for its peers.
	lookup,cancel:=context.WithTimeout(context.WithoutCancel(ctx),time.Second)
	pending.project,pending.err=a.resolve(lookup,digest,scope)
	cancel()
	a.mu.Lock()
	delete(a.resolving,key)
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

// Opt-in candidate: reuse the existing fair queue without increasing the active
// authentication budget. Pending unauthenticated requests are bounded both
// globally and per digest, and no completed authorization is cached.
func (a *projectAdmission) enableBoundedAuthWait(wait time.Duration, maxWaiting, maxWaitingPerKey int) {
	a.authQueue = &fairWriter{
		capacity: cap(a.auth), perProject: a.authPerKey,
		maxWaiting: maxWaiting, maxWaitingPerProject: maxWaitingPerKey,
	}
	a.authWait = wait
}

func (a *projectAdmission) acquireAuthContext(ctx context.Context, digest [32]byte) (func(), string) {
	if a.authQueue == nil {
		return a.acquireAuthWithReason(digest)
	}
	wait, cancel := context.WithTimeout(ctx, a.authWait)
	defer cancel()
	release := a.authQueue.acquire(wait, string(digest[:]))
	if release == nil {
		return nil, "auth_bounded_wait"
	}
	return release, ""
}

// Queue only credential lookups. The write transaction still authorizes every event.
func newRuntimeAdmission(ingress postgresStore, bounded bool) *projectAdmission {
	gate := newProjectAdmission(4, 32, ingress.resolveAdmissionProject)
	if bounded {
		gate.enableBoundedAuthWait(250*time.Millisecond, 8, 4)
	}
	return gate
}

// newDefaultRuntimeAdmission protects shared API capacity without a customer
// feature flag or a fixed per-project request rate. Each mutation still resolves
// and verifies its canonical project and scope; all queued work is bounded.
func newDefaultRuntimeAdmission(ingress postgresStore) *projectAdmission {
	// Bounded request slots allow eligible same-route writes to batch while
	// the writer pool remains at its separately configured connection budget.
	gate := newProjectAdmission(4, 32, ingress.resolveAdmissionProject)
	gate.enableBoundedAuthWait(250*time.Millisecond, 8, 4)
	gate.enableBoundedLocalWait()
	return gate
}
