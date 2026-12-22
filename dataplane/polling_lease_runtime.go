package main

import (
	"context"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type leasedPollingEvent struct {
	pollingEvent
	LeaseID        string    `json:"lease_id"`
	LeaseExpiresAt time.Time `json:"lease_expires_at"`
}

type leasedPollingStore interface {
	claimPollingLease(context.Context, [32]byte, pollingTarget, int) ([]leasedPollingEvent, error)
	acknowledgePollingLease(context.Context, [32]byte, pollingTarget, string, int64) (int64, error)
}

type pollingLeaseRenewer interface {
	renewPollingLease(context.Context, [32]byte, pollingTarget, string, int64) (time.Time, error)
}

type pollingLeaseRuntimeStore struct{ db *pgxpool.Pool }

func (s pollingLeaseRuntimeStore) claimPollingLease(ctx context.Context, digest [32]byte, target pollingTarget, limit int) ([]leasedPollingEvent, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
        SELECT item_position,item_event_id::text,item_event_type,item_payload,item_created_at,
               item_lease_id::text,item_lease_expires_at
        FROM hookstride_data.poll_runtime_lease_batch($1,$2::uuid,$3::uuid,$4::uuid,$5,$6)
        ORDER BY item_position`, digest[:], target.project, target.destination, target.consumer, limit, defaultMaxPollBatchBytes)
	if err != nil {
		return nil, err
	}
	result, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (leasedPollingEvent, error) {
		var item leasedPollingEvent
		err := row.Scan(&item.Position, &item.ID, &item.Type, &item.Payload, &item.Created, &item.LeaseID, &item.LeaseExpiresAt)
		return item, err
	})
	if err != nil {
		return nil, err
	}
	// A claim is never disclosed before the lease transaction commits.
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}
func (s pollingLeaseRuntimeStore) acknowledgePollingLease(ctx context.Context, digest [32]byte, target pollingTarget, leaseID string, position int64) (int64, error) {
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.ReadCommitted})
	if err != nil {
		return 0, err
	}
	defer tx.Rollback(ctx)
	var acknowledged int64
	err = tx.QueryRow(ctx, `SELECT hookstride_data.poll_runtime_lease_ack($1,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6)`,
		digest[:], target.project, target.destination, target.consumer, leaseID, position).Scan(&acknowledged)
	if err != nil {
		return 0, err
	}
	if err := tx.Commit(ctx); err != nil {
		return 0, err
	}
	return acknowledged, nil
}
func (s pollingLeaseRuntimeStore) renewPollingLease(ctx context.Context, digest [32]byte, target pollingTarget, leaseID string, position int64) (time.Time, error) {
	var expires time.Time
	// One implicit transaction; QueryRow/Scan confirms server completion
	// before the new database deadline is sent to the caller.
	err := s.db.QueryRow(ctx, `
		SELECT hookstride_data.poll_runtime_lease_renew($1,$2::uuid,$3::uuid,$4::uuid,$5::uuid,$6)
	`, digest[:], target.project, target.destination, target.consumer, leaseID, position).Scan(&expires)
	return expires, err
}

func pollingLeaseRuntimeReady(ctx context.Context, db *pgxpool.Pool, targetID string) bool {
	if db == nil || !uuidPattern.MatchString(targetID) || targetID == "00000000-0000-0000-0000-000000000000" {
		return false
	}
	var ready bool
	return db.QueryRow(ctx, "SELECT hookstride_data.polling_lease_runtime_ready($1::uuid)", targetID).Scan(&ready) == nil && ready
}
func commissionedPollingLeaseConfig(dsn, command, target string, primary *pgxpool.Config, fleet, idle bool) (*pgxpool.Config, error) {
	if !fleet || idle || primary == nil || !uuidPattern.MatchString(target) ||
		target == "00000000-0000-0000-0000-000000000000" {
		return nil, errPollingRuntimeUnavailable
	}
	cfg, err := parsePollingRuntimeDSN(dsn)
	if err != nil {
		return nil, err
	}
	runtime, writer := cfg.ConnConfig, primary.ConnConfig
	if runtime.User != "hookstride_go_polling_runtime" || runtime.User == writer.User ||
		runtime.Database != writer.Database {
		return nil, errPollingRuntimeUnavailable
	}
	switch command {
	case "staging-serve-public-ingress":
		if runtime.Database != "hookstride_go_staging" {
			return nil, errPollingRuntimeUnavailable
		}
	case "serve-public-ingress":
		// Production cannot use a local plaintext or alternate cluster
		// connection, even if the optional runtime DSN looks plausible.
		if runtime.Database != "hookstride" || runtime.TLSConfig == nil ||
			runtime.TLSConfig.InsecureSkipVerify || runtime.TLSConfig.ServerName != runtime.Host ||
			runtime.Host != writer.Host || runtime.Port != writer.Port {
			return nil, errPollingRuntimeUnavailable
		}
	default:
		return nil, errPollingRuntimeUnavailable
	}
	return cfg, nil
}

func pollingLeasePublicRuntimeReady(ctx context.Context, pool *pgxpool.Pool, target string) bool {
	var ready bool
	return pool.QueryRow(ctx, "SELECT hookstride_data.polling_lease_public_ready($1::uuid)", target).
		Scan(&ready) == nil && ready
}

func maintainPollingLeaseRuntimeReceipt(ctx context.Context, pool *pgxpool.Pool, targetID string) {
	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()
	for {
		deadline, cancel := context.WithTimeout(ctx, 2*time.Second)
		pollingLeaseRuntimeReady(deadline, pool, targetID)
		cancel()
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

type pollingLeaseEndpoint struct {
	store        leasedPollingStore
	check        func(context.Context) bool
	mu           sync.Mutex
	checkedUntil time.Time
	healthy      bool
}

func (p *pollingLeaseEndpoint) available(ctx context.Context) bool {
	if p == nil || p.store == nil || p.check == nil {
		return false
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	now := time.Now()
	if now.Before(p.checkedUntil) {
		return p.healthy
	}
	deadline, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	p.healthy = p.check(deadline)
	window := time.Second
	if p.healthy {
		window = 5 * time.Second
	}
	p.checkedUntil = now.Add(window)
	return p.healthy
}
func (p *pollingLeaseEndpoint) claimPollingLease(ctx context.Context, digest [32]byte, target pollingTarget, limit int) ([]leasedPollingEvent, error) {
	if !p.available(ctx) {
		return nil, errPollingRuntimeUnavailable
	}
	return p.store.claimPollingLease(ctx, digest, target, limit)
}
func (p *pollingLeaseEndpoint) acknowledgePollingLease(ctx context.Context, digest [32]byte, target pollingTarget, leaseID string, position int64) (int64, error) {
	if !p.available(ctx) {
		return 0, errPollingRuntimeUnavailable
	}
	return p.store.acknowledgePollingLease(ctx, digest, target, leaseID, position)
}

func (p *pollingLeaseEndpoint) renewPollingLease(ctx context.Context, digest [32]byte, target pollingTarget, leaseID string, position int64) (time.Time, error) {
	if !p.available(ctx) {
		return time.Time{}, errPollingRuntimeUnavailable
	}
	store, ok := p.store.(pollingLeaseRenewer)
	if !ok {
		return time.Time{}, errPollingRuntimeUnavailable
	}
	return store.renewPollingLease(ctx, digest, target, leaseID, position)
}

func pollingLeaseRoutes(store leasedPollingStore) http.Handler {
	mux := http.NewServeMux()
	limiter := newPollingRateLimiter(defaultEmptyPollRateLimit, defaultEmptyPollRateWindow, defaultPollingLimiterMaxKey)
	handle := func(operation string) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Cache-Control", "no-store")
			digest, ok := pollingKeyDigest(r)
			if !ok {
				w.Header().Set("WWW-Authenticate", "Bearer")
				writeError(w, http.StatusUnauthorized, "invalid polling credential")
				return
			}
			target := pollingTarget{r.PathValue("project"), r.PathValue("destination"), r.PathValue("consumer")}
			if !uuidPattern.MatchString(target.project) || !uuidPattern.MatchString(target.destination) || !uuidPattern.MatchString(target.consumer) {
				writeError(w, http.StatusBadRequest, "invalid polling target")
				return
			}
			if operation != "poll" {
				var body struct {
					LeaseID  string `json:"lease_id"`
					Position string `json:"position"`
				}
				if !parsePollingBody(w, r, &body) || !uuidPattern.MatchString(body.LeaseID) || body.LeaseID == "00000000-0000-0000-0000-000000000000" {
					writeError(w, http.StatusBadRequest, "invalid polling lease request")
					return
				}
				position, err := strconv.ParseInt(body.Position, 10, 64)
				if err != nil || position < 1 || strconv.FormatInt(position, 10) != body.Position {
					writeError(w, http.StatusBadRequest, "invalid polling lease position")
					return
				}
				if operation == "renew" {
					renewer, ok := store.(pollingLeaseRenewer)
					if !ok {
						writePollingError(w, errPollingRuntimeUnavailable)
						return
					}
					expires, err := renewer.renewPollingLease(r.Context(), digest, target, body.LeaseID, position)
					if err != nil {
						writePollingError(w, err)
						return
					}
					writeJSON(w, http.StatusOK, map[string]any{
						"lease_id": body.LeaseID, "position": body.Position, "lease_expires_at": expires.UTC(),
					})
					return
				}
				acknowledged, err := store.acknowledgePollingLease(r.Context(), digest, target, body.LeaseID, position)
				if err != nil {
					writePollingError(w, err)
					return
				}
				writeJSON(w, http.StatusOK, map[string]string{"acknowledged_position": strconv.FormatInt(acknowledged, 10), "acknowledged_delivery_position": body.Position})
				return
			}
			body := struct {
				Limit int `json:"limit"`
			}{Limit: 10}
			if !parsePollingBody(w, r, &body) || body.Limit < 1 || body.Limit > 10 {
				writeError(w, http.StatusBadRequest, "invalid polling limit")
				return
			}
			events, err := store.claimPollingLease(r.Context(), digest, target, body.Limit)
			if err != nil {
				writePollingError(w, err)
				return
			}
			if len(events) == 0 {
				key := strings.ToLower(target.project) + ":" + strings.ToLower(target.destination) + ":" + strings.ToLower(target.consumer)
				if allowed, retry := limiter.allow(key, time.Now().UTC()); !allowed {
					secs := max(1, int(retry.Seconds()))
					w.Header().Set("Retry-After", strconv.Itoa(secs))
					writeJSON(w, http.StatusTooManyRequests, map[string]string{"code": "POLLING_RATE_LIMITED", "detail": "too many empty polls"})
					return
				}
			}
			if events == nil {
				events = []leasedPollingEvent{}
			}
			writeJSONNoEscape(w, http.StatusOK, map[string]any{"events": events})
		}
	}
	slots := make(chan struct{}, 4)
	mux.HandleFunc("POST /api/v2/polling/{project}/{destination}/{consumer}/poll/{$}", bounded(slots, handle("poll")))
	mux.HandleFunc("POST /api/v2/polling/{project}/{destination}/{consumer}/ack/{$}", bounded(slots, handle("ack")))
	mux.HandleFunc("POST /api/v2/polling/{project}/{destination}/{consumer}/renew/{$}", bounded(slots, handle("renew")))
	return mux
}
