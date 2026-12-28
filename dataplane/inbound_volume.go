package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const maxInboundVolumeSources = 100

type inboundVolumeStore interface {
	inboundSourceVolume(context.Context, [32]byte, string, []string, *time.Time) (inboundVolumeSnapshot, error)
}

type inboundVolumeSnapshot struct {
	Project          string           `json:"project"`
	WindowStart      time.Time        `json:"window_start"`
	WindowEnd        time.Time        `json:"window_end"`
	CoverageComplete bool             `json:"coverage_complete"`
	Counts           map[string]int64 `json:"counts"`
}

// Keep receipt counts on the private dashboard path: this is not a public
// provider callback or a delivery-attempt metric.
func (a api) inboundVolume(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	query := r.URL.Query()
	sources := query["source"]
	if len(sources) == 0 || len(sources) > maxInboundVolumeSources {
		writeError(w, http.StatusBadRequest, "Choose between 1 and 100 source IDs.")
		return
	}
	for name := range query {
		if name != "source" && name != "window_end" {
			writeError(w, http.StatusBadRequest, "Invalid volume filter.")
			return
		}
	}
	var windowEnd *time.Time
	if values, exists := query["window_end"]; exists {
		if len(values) != 1 {
			writeError(w, http.StatusBadRequest, "Supply one observation window.")
			return
		}
		end, err := time.Parse(time.RFC3339Nano, values[0])
		now := time.Now()
		if err != nil || end.Before(now.Add(-2*time.Minute)) || end.After(now.Add(5*time.Second)) {
			writeError(w, http.StatusBadRequest, "Observation window must be current.")
			return
		}
		windowEnd = &end
	}
	seen := make(map[string]bool, len(sources))
	for i, source := range sources {
		source = strings.ToLower(source)
		if !uuidPattern.MatchString(source) || seen[source] {
			writeError(w, http.StatusBadRequest, "Source IDs must be unique UUIDs.")
			return
		}
		sources[i] = source
		seen[source] = true
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	snapshot, err := a.inboundVolumeReader.inboundSourceVolume(ctx, digest, project, sources, windowEnd)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, snapshot)
}

func (s postgresStore) inboundSourceVolume(ctx context.Context, digest [32]byte, project string, sources []string, windowEnd *time.Time) (inboundVolumeSnapshot, error) {
	snapshot := inboundVolumeSnapshot{}
	// Authorization and aggregation share a statement snapshot. Never count
	// receipts by source ID alone; project is part of the receipt identity.
	err := s.db.QueryRow(ctx, `
		WITH authorized AS (
			SELECT p.id FROM hookstride_data.scoped_history_keys k
			JOIN hookstride_data.projects p ON p.id=k.project_id
			WHERE k.digest=$1 AND p.id=$2::uuid AND p.active AND p.environment='production' AND k.revoked_at IS NULL
			  AND hookstride_data.key_scope_allowed(k.scopes, 'metrics:read')
			  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
			  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
		), bounds AS (
			SELECT COALESCE($4::timestamptz, statement_timestamp()) - interval '24 hours' AS start_at,
			       COALESCE($4::timestamptz, statement_timestamp()) AS end_at
		), coverage AS (
			SELECT COALESCE(
				(SELECT started_at <= bounds.start_at
				 FROM hookstride_data.inbound_volume_epoch WHERE singleton), false
			) AS complete FROM bounds
		)
		SELECT a.id::text, b.start_at, b.end_at, coverage.complete,
			COALESCE((
				SELECT jsonb_object_agg(counts.source_id::text, counts.total)
				FROM (
					SELECT r.source_id, count(*) AS total
					FROM hookstride_data.inbound_receipts r
					WHERE r.project_id=a.id AND coverage.complete
					  AND r.accepted_at >= b.start_at AND r.accepted_at < b.end_at
					  AND r.source_id = ANY(ARRAY(SELECT unnest($3::text[])::uuid))
					GROUP BY r.source_id
				) counts
			), '{}'::jsonb)
		FROM authorized a CROSS JOIN bounds b CROSS JOIN coverage
	`, digest[:], project, sources, windowEnd).Scan(
		&snapshot.Project, &snapshot.WindowStart, &snapshot.WindowEnd,
		&snapshot.CoverageComplete, &snapshot.Counts,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return inboundVolumeSnapshot{}, errAuthorization
	}
	if err != nil {
		return inboundVolumeSnapshot{}, err
	}
	if !snapshot.CoverageComplete {
		snapshot.Counts = nil
	}
	return snapshot, nil
}
