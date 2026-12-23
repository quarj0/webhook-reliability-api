package main

import (
	"crypto/sha256"
	"errors"
	"net/http"
	"strings"
)

const maxBulkReplay = 25

type bulkReplayRequest struct {
	EventIDs []string `json:"event_ids"`
}

type bulkReplayItem struct {
	SourceID string `json:"source_event_id"`
	EventID  string `json:"event_id,omitempty"`
	Status   int    `json:"status"`
	Code     string `json:"code,omitempty"`
	RetryAfterSeconds int `json:"retry_after_seconds,omitempty"`
}

func (a api) deadLetters(w http.ResponseWriter, r *http.Request) {
	// Failed events are already durable terminal records. Reuse the same
	// tenant-scoped history, retention and pagination without copying payloads.
	q := r.URL.Query()
	q.Set("status", "failed")
	r.URL.RawQuery = q.Encode()
	a.listEvents(w, r)
}

func (a api) bulkReplay(w http.ResponseWriter, r *http.Request) {
	digest, key, ok := authorizeIntake(w, r, true)
	if !ok {
		return
	}
	var input bulkReplayRequest
	if !decodeIntake(w, r, 8192, &input) {
		return
	}
	if len(input.EventIDs) == 0 || len(input.EventIDs) > maxBulkReplay {
		writeError(w, http.StatusBadRequest, "provide 1 to 25 event IDs")
		return
	}
	// Validate the entire selection before accepting any event.
	seen := make(map[string]bool, len(input.EventIDs))
	for i, id := range input.EventIDs {
		id = strings.ToLower(id)
		if !uuidPattern.MatchString(id) || seen[id] {
			writeError(w, http.StatusBadRequest, "event IDs must be unique UUIDs")
			return
		}
		seen[id] = true
		input.EventIDs[i] = id
	}

	items := make([]bulkReplayItem, 0, len(input.EventIDs))
	for _, source := range input.EventIDs {
		item := bulkReplayItem{SourceID: source}
		// Match single-replay receipt semantics: the key is scoped to this
		// original event, so repeating or overlapping a batch is safe.
		scope := "replay:" + source
		if r.Context().Err() != nil {
			item.Status, item.Code = http.StatusServiceUnavailable, "REPLAY_NOT_ATTEMPTED"
			item.RetryAfterSeconds = 1
		} else {
			accepted, duplicate, err := a.writes.accept(r.Context(), digest, acceptance{
				Scope: scope, Key: key, Fingerprint: sha256.Sum256([]byte(scope)), ReplayedFrom: source, BulkReplay: true,
			})
			switch {
			case err == nil && len(accepted) == 1:
				item.EventID = accepted[0].ID
				item.Status = http.StatusCreated
				if duplicate {
					item.Status = http.StatusOK
				}
			case errors.Is(err, errAuthorization):
				if len(items) == 0 {
					writeStoreError(w, err)
					return
				}
				item.Status, item.Code = http.StatusUnauthorized, "UNAUTHORIZED"
			case errors.Is(err, errNotFound):
				item.Status, item.Code = http.StatusNotFound, "EVENT_NOT_FOUND"
			case errors.Is(err, errStoredPayloadBudget):
				item.Status, item.Code = http.StatusConflict, "STORED_PAYLOAD_UNAVAILABLE"
			case errors.Is(err, errNotReplayable):
				item.Status, item.Code = http.StatusConflict, "EVENT_NOT_REPLAYABLE"
			case errors.Is(err, errConflict):
				item.Status, item.Code = http.StatusConflict, "IDEMPOTENCY_KEY_CONFLICT"
			case errors.Is(err, errDestination):
				item.Status, item.Code = http.StatusBadRequest, "DESTINATION_UNAVAILABLE"
			case errors.Is(err, errQuota):
				item.Status, item.Code = http.StatusTooManyRequests, "EVENT_QUOTA_EXCEEDED"
			default:
				item.Status, item.Code = http.StatusServiceUnavailable, "REPLAY_UNCONFIRMED"
				item.RetryAfterSeconds = 1
			}
		}
		items = append(items, item)
	}
	// Each item is an independent transaction. A successful HTTP response
	// describes the batch, not a guarantee that every item was accepted.
	writeJSON(w, http.StatusOK, map[string]any{"results": items})
}
