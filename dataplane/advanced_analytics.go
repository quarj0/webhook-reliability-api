package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

//go:embed advanced_analytics_core.sql
var advancedAnalyticsCore string

const advancedAnalyticsGo = `
WITH scope AS MATERIALIZED (
 SELECT p.id AS project_id,p.log_retention_days AS retention_days,statement_timestamp() AS end_at
 FROM hookstride_data.dashboard_read_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
 WHERE k.digest=$1 AND p.id=$2::uuid AND p.active AND p.environment='production'
  AND p.config_expires_at>statement_timestamp() AND isfinite(p.config_expires_at)
  AND p.log_retention_days BETWEEN 1 AND 366
  AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=$1)=1
), bounds AS MATERIALIZED (
 SELECT *, $3::text AS window, end_at-make_interval(secs=>$4::int) AS requested_start,
 greatest(end_at-make_interval(secs=>$4::int),end_at-make_interval(secs=>retention_days*86400)) AS current_start,
 CASE WHEN make_interval(secs=>$4::int*2)<=make_interval(secs=>retention_days*86400)
      THEN end_at-make_interval(secs=>$4::int*2) END AS previous_start,
 make_interval(secs=>$5::int) AS step FROM scope
), candidate_events AS MATERIALIZED (
 SELECT e.id,e.destination_id,s.id AS source_id,e.status,e.created_at,NULL::timestamptz AS delivered_at
 FROM bounds b JOIN hookstride_data.events e ON e.project_id=b.project_id
 JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id) AND d.transport='http'
 LEFT JOIN hookstride_data.inbound_source_configs s ON (s.project_id,s.id)=(e.project_id,e.source_id)
 WHERE e.created_at>=coalesce(b.previous_start,b.current_start) AND e.created_at<b.end_at
  AND e.status NOT IN ('held_for_credits','expired_for_credits')
 ORDER BY e.created_at DESC,e.id DESC LIMIT 550001
), candidate_attempts AS MATERIALIZED (
 SELECT a.event_id,a.attempt_number,a.finished_at,a.http_status,a.outcome='delivered' AS successful,
 a.dispatch_duration_us/1000.0 AS dispatch_ms,a.receiver_response_us/1000.0 AS receiver_ms,
 CASE WHEN a.outcome='delivered' THEN NULL
      WHEN a.http_status BETWEEN 300 AND 399 THEN 'http_3xx'
      WHEN a.http_status BETWEEN 400 AND 499 THEN 'http_4xx'
      WHEN a.http_status BETWEEN 500 AND 599 THEN 'http_5xx'
      WHEN a.failure_type IN ('destination_concurrency','circuit_open','network_policy','proxy_unavailable','proxy_tunnel_unconfirmed','destination_config_unavailable','invalid_payload_contract') THEN a.failure_type
      ELSE 'transport_or_unknown' END AS failure_kind
 FROM candidate_events e JOIN hookstride_data.delivery_attempts a ON a.event_id=e.id
 CROSS JOIN bounds b WHERE a.finished_at>=e.created_at AND a.finished_at<b.end_at
 AND (SELECT count(*) FROM candidate_events)<=550000 LIMIT 2000001
)
`

const analyticsMaxResponseBytes = 2 * 1024 * 1024

var errAnalyticsTooLarge = errors.New("analytics window exceeds bounded exact aggregation")

type analyticsReader interface {
	advancedAnalytics(context.Context, [32]byte, string, string) (json.RawMessage, error)
}

func (a api) advancedAnalytics(w http.ResponseWriter, r *http.Request) {
	if len(r.Header.Values("Authorization")) != 1 || len(r.Header.Values("X-Hookstride-Project")) != 1 {
		writeStoreError(w, errAuthorization)
		return
	}
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	params, parseErr := url.ParseQuery(r.URL.RawQuery)
	if parseErr != nil {
		writeError(w, http.StatusBadRequest, "invalid analytics window")
		return
	}
	window := "7d"
	if len(params) == 1 && len(params["window"]) == 1 {
		window = params.Get("window")
	} else if len(params) > 0 {
		writeError(w, http.StatusBadRequest, "invalid analytics window")
		return
	}
	if _, ok := throughputWindows[window]; !ok {
		writeError(w, http.StatusBadRequest, "invalid analytics window")
		return
	}
	if a.analyticsReader == nil {
		writeError(w, http.StatusServiceUnavailable, "advanced analytics unavailable")
		return
	}
	// Keep the server's existing 10-second write deadline for all other
	// endpoints. Only authenticated advanced analytics can extend its own
	// deadline to fit the measured long-window exact query.
	if err := http.NewResponseController(w).SetWriteDeadline(time.Now().Add(19 * time.Second)); err != nil && !errors.Is(err, http.ErrNotSupported) {
		writeError(w, http.StatusServiceUnavailable, "advanced analytics unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 18*time.Second)
	defer cancel()
	result, err := a.analyticsReader.advancedAnalytics(ctx, digest, strings.ToLower(r.Header.Get("X-Hookstride-Project")), window)
	if errors.Is(err, errAnalyticsTooLarge) {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"code": "ANALYTICS_WINDOW_TOO_LARGE", "detail": "Choose a shorter analytics window."})
		return
	}
	if err != nil {
		writeStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "private, no-store")
	writeJSON(w, http.StatusOK, result)
}

func (s postgresStore) advancedAnalytics(ctx context.Context, digest [32]byte, project, window string) (json.RawMessage, error) {
	config, ok := throughputWindows[window]
	if !ok {
		return nil, errAuthorization
	}
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return nil, err
	}
	defer func() {
		cleanup, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		_ = tx.Rollback(cleanup)
	}()
	// Fixed per-query budget. The one-slot dedicated pool does not occupy
	// Basic metrics or intake connections. No sampled or truncated percentiles.
	if _, err = tx.Exec(ctx, "SET LOCAL statement_timeout='15000ms'"); err != nil {
		return nil, err
	}
	if _, err = tx.Exec(ctx, "SET LOCAL TimeZone='UTC'"); err != nil {
		return nil, err
	}
	// A skewed project can be estimated at one row. Nested loops then
	// rescan unindexed materialized event/attempt cohorts for every event.
	// Discourage them only here. Avoid JIT triggered by the planner's
	// penalty for unavoidable loops. Both settings reset on rollback.
	if _, err = tx.Exec(ctx, "SET LOCAL work_mem='16MB'; SET LOCAL enable_nestloop=off; SET LOCAL jit=off"); err != nil {
		return nil, err
	}
	var data []byte
	var invalidState bool
	err = tx.QueryRow(ctx, advancedAnalyticsGo+advancedAnalyticsCore, digest[:], project, window, config.seconds*config.buckets, config.seconds).Scan(&data, &invalidState)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errAuthorization
	}
	if err != nil {
		return nil, err
	}
	if invalidState {
		return nil, errors.New("unrecognized retained event state")
	}
	if data == nil {
		return nil, errAnalyticsTooLarge
	}
	if len(data) > analyticsMaxResponseBytes {
		return nil, errors.New("analytics response exceeds limit")
	}
	// The transaction is READ COMMITTED: after a long aggregate, recheck
	// the exact live digest/scope and publisher lease before releasing data.
	var receipt struct {
		Coverage struct {
			RetentionDays int `json:"retention_days"`
		} `json:"coverage"`
	}
	if err = json.Unmarshal(data, &receipt); err != nil {
		return nil, err
	}
	var valid bool
	err = tx.QueryRow(ctx, `SELECT EXISTS (
 SELECT 1 FROM hookstride_data.dashboard_read_keys k JOIN hookstride_data.projects p ON p.id=k.project_id
 WHERE k.digest=$1 AND p.id=$2::uuid AND p.active AND p.environment='production'
  AND p.config_expires_at>statement_timestamp() AND isfinite(p.config_expires_at)
  AND p.log_retention_days=$3 AND p.log_retention_days BETWEEN 1 AND 366
  AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=$1)=1
 )`, digest[:], project, receipt.Coverage.RetentionDays).Scan(&valid)
	if err != nil {
		return nil, err
	}
	if !valid {
		return nil, errAuthorization
	}
	if err = tx.Commit(ctx); err != nil {
		return nil, err
	}
	return json.RawMessage(data), nil
}
