package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// Credentials are derived for one immutable commissioned project+workspace+
// handoff and live in their own private grant table, never api_keys/history_keys.
type dashboardReplayScope struct{ project, workspace, handoff string }

func dashboardReplayDigest(r *http.Request) ([32]byte, dashboardReplayScope, bool) {
	var scope dashboardReplayScope
	fields := []struct {
		header string
		value  *string
	}{
		{"X-Hookstride-Project", &scope.project},
		{"X-Hookstride-Workspace", &scope.workspace},
		{"X-Hookstride-Handoff", &scope.handoff},
	}
	for _, field := range fields {
		value := r.Header.Values(field.header)
		if len(value) != 1 || !uuidPattern.MatchString(value[0]) || value[0] != strings.ToLower(value[0]) {
			return [32]byte{}, scope, false
		}
		*field.value = value[0]
	}
	auth := r.Header.Values("Authorization")
	if len(auth) != 1 {
		return [32]byte{}, scope, false
	}
	scheme, token, ok := strings.Cut(auth[0], " ")
	if !ok || !strings.EqualFold(scheme, "Bearer") || !strings.HasPrefix(token, "whrr_") || len(token) != 69 || token != strings.ToLower(token) {
		return [32]byte{}, scope, false
	}
	if _, err := hex.DecodeString(token[5:]); err != nil {
		return [32]byte{}, scope, false
	}
	return sha256.Sum256([]byte(token + "\x00" + scope.project + "\x00" + scope.workspace + "\x00" + scope.handoff)), scope, true
}

const dashboardReplayScopeSQL = `
	SELECT p.id::text,p.monthly_limit FROM hookstride_data.dashboard_replay_keys k
	JOIN hookstride_data.projects p ON p.id=k.project_id
	JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
	JOIN hookstride_data.workspace_intake_grants g ON
	  (g.workspace_id,g.allocation_id,g.allocation_epoch)=(b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
	JOIN hookstride_data.workspace_intake_grant_projects gp ON
	  (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
	WHERE k.digest=$1 AND p.id=$2::uuid AND k.workspace_id=$3::uuid AND b.workspace_id=k.workspace_id
	  AND k.handoff_epoch=$4::uuid AND p.delivery_authority_handoff_epoch=k.handoff_epoch
	  AND p.active AND p.environment='production' AND k.generation=p.config_generation
	  AND ($5::boolean=false OR k.bulk_allowed)
	  AND p.config_expires_at>clock_timestamp() AND k.expires_at>clock_timestamp()
	  AND g.expires_at>clock_timestamp() AND g.sealed_at IS NULL
`

func (s postgresStore) resolveDashboardReplayProject(ctx context.Context, digest [32]byte, scope dashboardReplayScope, bulk bool) (string, error) {
	var project string
	var limit *int64
	err := s.db.QueryRow(ctx, dashboardReplayScopeSQL, digest[:], scope.project, scope.workspace, scope.handoff, bulk).Scan(&project, &limit)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", errAuthorization
	}
	return project, err
}

func lockedDashboardReplayScope(ctx context.Context, tx pgx.Tx, digest [32]byte, scope dashboardReplayScope, bulk bool) (string, *int64, error) {
	var project string
	var limit *int64
	// Lock the exact project and projection, preventing a key/config/plan
	// replacement from racing acceptance. chargeQuota atomically revalidates
	// the finite current grant; do not lock the hot grant before metering.
	err := tx.QueryRow(ctx, dashboardReplayScopeSQL+" FOR SHARE OF p,k,b,gp", digest[:], scope.project, scope.workspace, scope.handoff, bulk).Scan(&project, &limit)
	if err == nil {
		// Recheck the wall clock after acquiring the locks, including when a
		// lock wait spans the credential or commissioned grant expiry.
		err = tx.QueryRow(ctx, dashboardReplayScopeSQL, digest[:], scope.project, scope.workspace, scope.handoff, bulk).Scan(&project, &limit)
	}
	if errors.Is(err, pgx.ErrNoRows) {
		err = errAuthorization
	}
	return project, limit, err
}

func (a api) authorizeDashboardReplay(w http.ResponseWriter, r *http.Request, bulk bool) ([32]byte, dashboardReplayScope, bool) {
	digest, scope, ok := dashboardReplayDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return digest, scope, false
	}
	release, stage := a.admission.acquireAuthContext(r.Context(), digest)
	if release == nil {
		a.admission.reject(w, http.StatusServiceUnavailable, stage)
		return digest, scope, false
	}
	defer release()
	ctx, cancel := context.WithTimeout(r.Context(), time.Second)
	defer cancel()
	project, err := a.dashboardReplayAuthorization(ctx, digest, scope, bulk)
	if err != nil {
		writeStoreError(w, err)
		return digest, scope, false
	}
	if project != scope.project {
		writeStoreError(w, errAuthorization)
		return digest, scope, false
	}
	return digest, scope, true
}

const privateReplayV2Base = "/internal/v2/dashboard-replay/"
const privateReplayV2Marker = "X-Hookstride-Private-Replay-V2"

// Legacy and canonical mounts share the same authorization, bounded admission
// and persisted replay identity. The canonical marker distinguishes a real
// missing event from a mixed-version route miss.
func (a api) registerDashboardReplayRoutes(mux *http.ServeMux) {
	register := func(method, legacy, canonical string, handler http.HandlerFunc) {
		mux.HandleFunc(method+" /api/v1/dashboard/"+legacy, handler)
		mux.HandleFunc(method+" "+privateReplayV2Base+canonical, func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set(privateReplayV2Marker, "1")
			w.Header().Set("Cache-Control", "private, no-store")
			handler(w, r)
		})
	}
	register("GET", "replay-capability/{$}", "capability/{$}", bounded(make(chan struct{}, 2), a.dashboardReplayCapability))
	register("POST", "replay/{$}", "single/{$}", bounded(make(chan struct{}, 4), func(w http.ResponseWriter, r *http.Request) { a.dashboardReplay(w, r, false) }))
	register("POST", "bulk-replay/{$}", "bulk/{$}", bounded(make(chan struct{}, 2), func(w http.ResponseWriter, r *http.Request) { a.dashboardReplay(w, r, true) }))
}

func (a api) dashboardReplayCapability(w http.ResponseWriter, r *http.Request) {
	digest, scope, ok := a.authorizeDashboardReplay(w, r, false)
	if !ok {
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), time.Second)
	defer cancel()
	project, err := a.dashboardReplayAuthorization(ctx, digest, scope, true)
	if err != nil && !errors.Is(err, errAuthorization) {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"project": scope.project, "single": true, "bulk": err == nil && project == scope.project, "max_batch": maxBulkReplay})
}

func (a api) dashboardReplay(w http.ResponseWriter, r *http.Request, bulk bool) {
	digest, scope, ok := a.authorizeDashboardReplay(w, r, bulk)
	if !ok {
		return
	}
	keys := r.Header.Values("Idempotency-Key")
	if len(keys) != 1 || !uuidPattern.MatchString(keys[0]) {
		writeError(w, http.StatusBadRequest, "a replay request UUID is required")
		return
	}
	key := "dashboard:" + strings.ToLower(keys[0])
	var input bulkReplayRequest
	if !decodeIntake(w, r, 8192, &input) {
		return
	}
	if len(input.EventIDs) == 0 || len(input.EventIDs) > maxBulkReplay || (!bulk && len(input.EventIDs) != 1) {
		writeError(w, http.StatusBadRequest, "invalid replay selection")
		return
	}
	seen := map[string]bool{}
	for i, id := range input.EventIDs {
		id = strings.ToLower(id)
		if !uuidPattern.MatchString(id) || seen[id] {
			writeError(w, http.StatusBadRequest, "event IDs must be unique UUIDs")
			return
		}
		seen[id] = true
		input.EventIDs[i] = id
	}
	// Share the same project-rate/concurrency/fairness gates as public intake.
	release := a.admission.enter(w, r, scope.project)
	if release == nil {
		return
	}
	defer release()
	results := make([]bulkReplayItem, 0, len(input.EventIDs))
	for _, source := range input.EventIDs {
		replayScope := "replay:" + source
		var accepted []event
		var dupe bool
		var err error
		if r.Context().Err() != nil {
			err = r.Context().Err()
		} else {
			accepted, dupe, err = a.writes.accept(r.Context(), digest, acceptance{
				Scope: replayScope, Key: key, Fingerprint: sha256.Sum256([]byte(replayScope)), ReplayedFrom: source, BulkReplay: bulk, DashboardReplay: &scope,
			})
		}
		if err == nil && len(accepted) != 1 {
			err = errors.New("unconfirmed replay")
		}
		if !bulk && err != nil {
			writeStoreError(w, err)
			return
		}
		item := bulkReplayItem{SourceID: source}
		switch {
		case err == nil:
			item.EventID = accepted[0].ID
			item.Status = http.StatusCreated
			if dupe {
				item.Status = http.StatusOK
			}
		case errors.Is(err, errAuthorization):
			item.Status, item.Code = http.StatusUnauthorized, "UNAUTHORIZED"
		case errors.Is(err, errNotFound):
			item.Status, item.Code = http.StatusNotFound, "EVENT_NOT_FOUND"
		case errors.Is(err, errStoredPayloadBudget):
			item.Status, item.Code = http.StatusConflict, "STORED_PAYLOAD_UNAVAILABLE"
		case errors.Is(err, errNotReplayable):
			item.Status, item.Code = http.StatusConflict, "EVENT_NOT_REPLAYABLE"
		case errors.Is(err, errQuota):
			item.Status, item.Code = http.StatusTooManyRequests, "EVENT_QUOTA_EXCEEDED"
		case errors.Is(err, errConflict):
			item.Status, item.Code = http.StatusConflict, "IDEMPOTENCY_KEY_CONFLICT"
		case errors.Is(err, errDestination):
			item.Status, item.Code = http.StatusBadRequest, "DESTINATION_UNAVAILABLE"
		default:
			item.Status, item.Code, item.RetryAfterSeconds = http.StatusServiceUnavailable, "REPLAY_UNCONFIRMED", 1
		}
		if !bulk {
			writeJSON(w, item.Status, item)
			return
		}
		results = append(results, item)
	}
	writeJSON(w, http.StatusOK, map[string]any{"results": results})
}
