package main

import (
	"context"
	"net/http"
	"strings"
	"time"
)

type throughputWindow struct {
	seconds int
	buckets int
}

var throughputWindows = map[string]throughputWindow{
	"1h": {600, 6}, "24h": {14400, 6}, "7d": {86400, 7}, "30d": {432000, 6},
}

type throughputBucket struct {
	Start     time.Time `json:"start"`
	Delivered int64     `json:"delivered"`
	Retried   int64     `json:"retried"`
	Failed    int64     `json:"failed"`
}

type throughputSnapshot struct {
	ObservedAt time.Time `json:"observed_at"`
	observationServing
	Project string             `json:"project"`
	Window  string             `json:"window"`
	Start   time.Time          `json:"start"`
	End     time.Time          `json:"end"`
	Buckets []throughputBucket `json:"buckets"`
}

type throughputReader interface {
	deliveryThroughput(context.Context, [32]byte, string, string) (throughputSnapshot, error)
}

func (a api) deliveryThroughput(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	window := "24h"
	params := r.URL.Query()
	if values, exists := params["window"]; exists && len(values) == 1 {
		window = values[0]
	}
	if _, ok := throughputWindows[window]; !ok || len(params) > 1 || (len(params) == 1 && len(params["window"]) != 1) {
		writeError(w, http.StatusBadRequest, "choose 1h, 24h, 7d or 30d")
		return
	}
	if a.throughputReader == nil {
		writeError(w, http.StatusServiceUnavailable, "delivery throughput unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	snapshot, err := a.throughputReader.deliveryThroughput(ctx, digest, strings.ToLower(r.Header.Get("X-Hookstride-Project")), window)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "private, no-store")
	snapshot.ObservedAt = snapshot.End
	snapshot.observationServing = observationServed(snapshot.ObservedAt, time.Now())
	writeJSON(w, http.StatusOK, snapshot)
}

func (s postgresStore) deliveryThroughput(ctx context.Context, digest [32]byte, project, window string) (throughputSnapshot, error) {
	config, ok := throughputWindows[window]
	if !ok {
		return throughputSnapshot{}, errAuthorization
	}
	// Read authorization, active destination configuration and all bins from one
	// database snapshot. A pending first attempt is not a retry. The event cohort
	// is bucketed by acceptance time, not individual attempts or billing receipts.
	rows, err := s.db.Query(ctx, `
		WITH bounds AS MATERIALIZED (
		    SELECT p.id, statement_timestamp() AS end_at,
		           statement_timestamp() - make_interval(secs => $2::int * $3::int) AS start_at,
		           make_interval(secs => $2::int) AS step
		    FROM hookstride_data.dashboard_read_keys k
		    JOIN hookstride_data.projects p ON p.id=k.project_id
		    WHERE k.digest=$1 AND p.id=$4::uuid AND p.active AND p.environment='production'
		      AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())
		), counts AS (
		    SELECT date_bin(b.step,e.created_at,b.start_at) AS bucket,
		           count(*) FILTER (WHERE e.status='delivered') AS delivered,
		           count(*) FILTER (WHERE e.status IN ('pending','delivering')
		               AND EXISTS (SELECT 1 FROM hookstride_data.delivery_attempts a
		                           WHERE a.event_id=e.id AND a.outcome='retry')) AS retried,
		           count(*) FILTER (WHERE e.status='failed') AS failed
		    FROM bounds b
		    JOIN hookstride_data.events e ON e.project_id=b.id
		    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id) AND d.active AND d.transport='http'
		    WHERE e.created_at>=b.start_at AND e.created_at<b.end_at
		    GROUP BY bucket
		)
		SELECT b.id::text,b.start_at,b.end_at, series.bucket,
		       coalesce(c.delivered,0),coalesce(c.retried,0),coalesce(c.failed,0)
		FROM bounds b CROSS JOIN LATERAL generate_series(b.start_at,b.end_at-b.step,b.step) AS series(bucket)
		LEFT JOIN counts c USING (bucket)
		ORDER BY series.bucket
	`, digest[:], config.seconds, config.buckets, project)
	if err != nil {
		return throughputSnapshot{}, err
	}
	defer rows.Close()
	result := throughputSnapshot{Window: window}
	for rows.Next() {
		var bucket throughputBucket
		if err := rows.Scan(&result.Project, &result.Start, &result.End, &bucket.Start, &bucket.Delivered, &bucket.Retried, &bucket.Failed); err != nil {
			return throughputSnapshot{}, err
		}
		bucket.Start = bucket.Start.UTC()
		result.Buckets = append(result.Buckets, bucket)
	}
	if err := rows.Err(); err != nil {
		return throughputSnapshot{}, err
	}
	if len(result.Buckets) != config.buckets {
		return throughputSnapshot{}, errAuthorization
	}
	result.Start = result.Start.UTC()
	result.End = result.End.UTC()
	return result, nil
}
