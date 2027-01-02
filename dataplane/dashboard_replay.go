package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"strings"
	"time"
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

// Production can execute the scoped function only. No table grants or
// customer API keys are needed, even for capability checks.
type dashboardReplayStore interface {
	dashboardReplayCall(context.Context, [32]byte, dashboardReplayScope, bool, string, string) (string, bool, error)
}

func (s postgresStore) dashboardReplayCall(ctx context.Context, digest [32]byte, scope dashboardReplayScope, bulk bool, source, request string) (string, bool, error) {
	var id string
	var duplicate bool
	err := s.db.QueryRow(ctx, `SELECT result_id::text, duplicate FROM hookstride_data.api_dashboard_replay(
        $1,$2::text::uuid,$3::text::uuid,$4::text::uuid,$5,nullif($6,'')::uuid,nullif($7,'')::uuid)`,
		digest[:], scope.project, scope.workspace, scope.handoff, bulk, source, request).Scan(&id, &duplicate)
	return id, duplicate, productionAcceptanceError(err)
}

func (a api) dashboardReplayAuthorization(ctx context.Context, digest [32]byte, scope dashboardReplayScope, bulk bool) (string, error) {
	id, _, err := a.replays.dashboardReplayCall(ctx, digest, scope, bulk, "", "")
	return id, err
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

func (a api) registerDashboardReplayRoutes(mux *http.ServeMux) {
	if a.replays == nil || a.admission == nil {
		return
	}
	register := func(method, path string, slots int, handler http.HandlerFunc) {
		mux.HandleFunc(method+" "+privateReplayV2Base+path+"/{$}", bounded(make(chan struct{}, slots), func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set(privateReplayV2Marker, "1")
			w.Header().Set("Cache-Control", "private, no-store")
			handler(w, r)
		}))
	}
	register("GET", "capability", 2, a.dashboardReplayCapability)
	register("POST", "single", 4, func(w http.ResponseWriter, r *http.Request) { a.dashboardReplay(w, r, false) })
	register("POST", "bulk", 2, func(w http.ResponseWriter, r *http.Request) { a.dashboardReplay(w, r, true) })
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
	key := strings.ToLower(keys[0])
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
		accepted, dupe, err := a.replays.dashboardReplayCall(r.Context(), digest, scope, bulk, source, key)
		if err == nil && (!uuidPattern.MatchString(accepted) || accepted == source) {
			err = errors.New("unconfirmed replay")
		}
		if !bulk && err != nil {
			writeStoreError(w, err)
			return
		}
		item := bulkReplayItem{SourceID: source}
		switch {
		case err == nil:
			item.EventID = accepted
			item.Status = http.StatusCreated
			if dupe {
				item.Status = http.StatusOK
			}
		case errors.Is(err, errAuthorization):
			item.Status, item.Code = http.StatusUnauthorized, "UNAUTHORIZED"
		case errors.Is(err, errNotFound):
			item.Status, item.Code = http.StatusNotFound, "EVENT_NOT_FOUND"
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
