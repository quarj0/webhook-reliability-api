package main

import (
	"context"
	"errors"
	"math"
	"net/http"
	"time"

	"github.com/jackc/pgx/v5"
)

type eventStats struct {
	Project string `json:"project"`
	Events  struct {
		Total       int64   `json:"total"`
		Delivered   int64   `json:"delivered"`
		Failed      int64   `json:"failed"`
		Pending     int64   `json:"pending"`
		SuccessRate float64 `json:"success_rate"`
	} `json:"events"`
}

func (a api) eventStats(w http.ResponseWriter, r *http.Request) {
	digest, ok := historyKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	stats, err := a.reads.stats(ctx, digest)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, stats)
}

func (s postgresStore) stats(ctx context.Context, digest [32]byte) (eventStats, error) {
	var result eventStats
	err := s.db.QueryRow(ctx, `
		SELECT p.id::text, totals.total, totals.delivered, totals.failed, totals.pending
		FROM hookstride_data.scoped_history_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		CROSS JOIN LATERAL (
		    SELECT count(*) AS total,
		           count(*) FILTER (WHERE status = 'delivered') AS delivered,
		           count(*) FILTER (WHERE status = 'failed') AS failed,
		           count(*) FILTER (WHERE status IN ('pending', 'delivering')) AS pending
		    FROM hookstride_data.events WHERE project_id = p.id
		) totals
		WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
		  AND hookstride_data.key_scope_allowed(k.scopes, 'metrics:read')
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())`,
		digest[:],
	).Scan(&result.Project, &result.Events.Total, &result.Events.Delivered, &result.Events.Failed, &result.Events.Pending)
	if errors.Is(err, pgx.ErrNoRows) {
		return eventStats{}, errAuthorization
	}
	if result.Events.Total > 0 {
		result.Events.SuccessRate = math.RoundToEven(10000*float64(result.Events.Delivered)/float64(result.Events.Total)) / 100
	}
	return result, err
}
