package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Polling tokens use an independent namespace, never the project key parser.
// Issuance must generate 32 random bytes and encode them as lowercase hex.
const pollingTokenPrefix = "whpc_"

func pollingKeyDigest(r *http.Request) ([32]byte, bool) {
	headers := r.Header.Values("Authorization")
	if len(headers) != 1 {
		return [32]byte{}, false
	}
	scheme, token, ok := strings.Cut(headers[0], " ")
	if !ok || !strings.EqualFold(scheme, "Bearer") ||
		!strings.HasPrefix(token, pollingTokenPrefix) || len(token) != len(pollingTokenPrefix)+64 ||
		token != strings.ToLower(token) {
		return [32]byte{}, false
	}
	if _, err := hex.DecodeString(token[len(pollingTokenPrefix):]); err != nil {
		return [32]byte{}, false
	}
	return sha256.Sum256([]byte(token)), true
}

type pollingTarget struct {
	project, destination, consumer string
}

type pollingEvent struct {
	Position int64           `json:"position,string"`
	ID       string          `json:"id"`
	Type     string          `json:"event_type"`
	Payload  json.RawMessage `json:"payload"`
	Created  time.Time       `json:"created_at"`
}

type pollingStore interface {
	poll(context.Context, [32]byte, pollingTarget, int) ([]pollingEvent, error)
	acknowledgePoll(context.Context, [32]byte, pollingTarget, int64) (int64, error)
}

func (s postgresStore) poll(ctx context.Context, digest [32]byte, target pollingTarget, limit int) ([]pollingEvent, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
		SELECT b.item_position,b.item_event_id::text,e.event_type,b.item_payload,e.created_at
		FROM hookstride_data.poll_with_credential_bounded($1,$2::uuid,$3::uuid,$4::uuid,$5,$6) b
		JOIN hookstride_data.events e ON e.id=b.item_event_id
		  AND e.project_id=$2::uuid AND e.destination_id=$3::uuid
		ORDER BY b.item_position
	`, digest[:], target.project, target.destination, target.consumer, limit, defaultMaxPollBatchBytes)
	if err != nil {
		return nil, err
	}
	result, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (pollingEvent, error) {
		var item pollingEvent
		err := row.Scan(&item.Position, &item.ID, &item.Type, &item.Payload, &item.Created)
		return item, err
	})
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func (s postgresStore) acknowledgePoll(ctx context.Context, digest [32]byte, target pollingTarget, position int64) (int64, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return 0, err
	}
	defer tx.Rollback(ctx)
	var acknowledged int64
	err = tx.QueryRow(ctx, `
		SELECT hookstride_data.ack_with_credential($1,$2::uuid,$3::uuid,$4::uuid,$5)
	`, digest[:], target.project, target.destination, target.consumer, position).Scan(&acknowledged)
	if err != nil {
		return 0, err
	}
	if err := tx.Commit(ctx); err != nil {
		return 0, err
	}
	return acknowledged, nil
}

func writePollingError(w http.ResponseWriter, err error) {
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) {
		switch pgErr.Code {
		case "HSP03", "P0002":
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeJSON(w, http.StatusUnauthorized, map[string]string{"code": "INVALID_POLLING_CREDENTIAL", "detail": "invalid polling credential"})
			return
		case "HSP01":
			writeJSON(w, http.StatusConflict, map[string]string{"code": "POLLING_RETENTION_GAP", "detail": "consumer fell behind retained events"})
			return
		case "HSP07":
			writeJSON(w, http.StatusConflict, map[string]string{"code": "POLLING_PAYLOAD_UNAVAILABLE", "detail": "the next stored payload exceeds the safe read budget; no position was acknowledged"})
			return
		case "HSP06":
			writeJSON(w, http.StatusConflict, map[string]string{"code": "POLLING_LEASE_EXPIRED", "detail": "polling lease is stale or unavailable"})
			return
		case "HSP02":
			writeJSON(w, http.StatusConflict, map[string]string{"code": "POLLING_ACK_OUT_OF_RANGE", "detail": "position exceeds delivered window"})
			return
		case "22023":
			writeError(w, http.StatusBadRequest, "invalid polling request")
			return
		}
	}
	w.Header().Set("Retry-After", "1")
	writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "POLLING_UNCONFIRMED", "detail": "polling operation could not be confirmed"})
}

func parsePollingBody(w http.ResponseWriter, r *http.Request, dst any) bool {
	r.Body = http.MaxBytesReader(w, r.Body, 1024)
	decoder := json.NewDecoder(r.Body)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(dst); err != nil {
		return false
	}
	var extra any
	return decoder.Decode(&extra) == io.EOF
}

func writeJSONNoEscape(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	enc := json.NewEncoder(w)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(body)
}

func pollingRoutes(store pollingStore) http.Handler {
	return pollingRoutesWithLimiter(
		store,
		newPollingRateLimiter(defaultEmptyPollRateLimit, defaultEmptyPollRateWindow, defaultPollingLimiterMaxKey),
	)
}

// Isolated route registration for acceptance tests. Do not attach this mux to
// the public runtime until routing, retention, entitlement and gateway gates pass.
func pollingRoutesWithLimiter(store pollingStore, emptyLimiter *pollingRateLimiter) http.Handler {
	mux := http.NewServeMux()
	handle := func(ack bool) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			digest, ok := pollingKeyDigest(r)
			if !ok {
				w.Header().Set("WWW-Authenticate", "Bearer")
				writeError(w, http.StatusUnauthorized, "invalid polling credential")
				return
			}
			target := pollingTarget{r.PathValue("project"), r.PathValue("destination"), r.PathValue("consumer")}
			if !uuidPattern.MatchString(target.project) || !uuidPattern.MatchString(target.destination) ||
				!uuidPattern.MatchString(target.consumer) {
				writeError(w, http.StatusBadRequest, "invalid polling target")
				return
			}
			if ack {
				var body struct {
					Position string `json:"position"`
				}
				if !parsePollingBody(w, r, &body) {
					writeError(w, http.StatusBadRequest, "invalid acknowledgement")
					return
				}
				position, err := strconv.ParseInt(body.Position, 10, 64)
				if err != nil || position < 0 || strconv.FormatInt(position, 10) != body.Position {
					writeError(w, http.StatusBadRequest, "invalid acknowledgement position")
					return
				}
				acknowledged, err := store.acknowledgePoll(r.Context(), digest, target, position)
				if err != nil {
					writePollingError(w, err)
					return
				}
				writeJSON(w, http.StatusOK, map[string]string{"acknowledged_position": strconv.FormatInt(acknowledged, 10)})
				return
			}
			body := struct {
				Limit int `json:"limit"`
			}{Limit: 10}
			// Conservative initial response bound; not a commercial plan limit.
			if !parsePollingBody(w, r, &body) || body.Limit < 1 || body.Limit > 10 {
				writeError(w, http.StatusBadRequest, "invalid polling limit")
				return
			}
			events, err := store.poll(r.Context(), digest, target, body.Limit)
			if err != nil {
				writePollingError(w, err)
				return
			}
			if len(events) == 0 && emptyLimiter != nil {
				scopeKey := strings.ToLower(target.project) + ":" + strings.ToLower(target.destination) + ":" + strings.ToLower(target.consumer)
				if allowed, retryAfter := emptyLimiter.allow(scopeKey, time.Now().UTC()); !allowed {
					secs := int(retryAfter.Seconds())
					if secs < 1 {
						secs = 1
					}
					w.Header().Set("Retry-After", strconv.Itoa(secs))
					writeJSON(w, http.StatusTooManyRequests, map[string]string{
						"code":   "POLLING_RATE_LIMITED",
						"detail": "too many empty polls",
					})
					return
				}
			}
			if events == nil {
				events = []pollingEvent{}
			}
			writeJSONNoEscape(w, http.StatusOK, map[string]any{"events": events})
		}
	}
	slots := make(chan struct{}, 4)
	mux.HandleFunc("POST /api/v2/polling/{project}/{destination}/{consumer}/poll/{$}", bounded(slots, handle(false)))
	mux.HandleFunc("POST /api/v2/polling/{project}/{destination}/{consumer}/ack/{$}", bounded(slots, handle(true)))
	return mux
}
