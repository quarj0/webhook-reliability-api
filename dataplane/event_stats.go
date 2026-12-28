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
		Total             int64   `json:"total"`
		Delivered         int64   `json:"delivered"`
		Failed            int64   `json:"failed"`
		Pending           int64   `json:"pending"`
		Polling           int64   `json:"polling"`
		HeldForCredits    int64   `json:"held_for_credits"`
		ExpiredForCredits int64   `json:"expired_for_credits"`
		SuccessRate       float64 `json:"success_rate"`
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
	if s.productionAPI() {
		return s.restrictedStats(ctx, digest)
	}
	var result eventStats
	err := s.db.QueryRow(ctx, `
		SELECT p.id::text, totals.total, totals.delivered, totals.failed, totals.pending, totals.polling,totals.held,totals.expired
		FROM hookstride_data.scoped_history_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		CROSS JOIN LATERAL (
		    SELECT count(*) FILTER (WHERE e.status NOT IN ('held_for_credits','expired_for_credits')) AS total,
		           count(*) FILTER (WHERE d.transport='http' AND e.status='delivered') AS delivered,
		           count(*) FILTER (WHERE d.transport='http' AND e.status='failed') AS failed,
		           count(*) FILTER (WHERE d.transport='http' AND e.status IN ('pending', 'delivering')) AS pending,
                   count(*) FILTER (WHERE d.transport='polling' AND e.status NOT IN ('held_for_credits','expired_for_credits')) AS polling,
                   count(*) FILTER (WHERE e.status='held_for_credits' AND e.credit_hold_expires_at>statement_timestamp()) AS held,
                   count(*) FILTER (WHERE e.status='expired_for_credits' OR (e.status='held_for_credits' AND e.credit_hold_expires_at<=statement_timestamp())) AS expired
            FROM hookstride_data.events e JOIN hookstride_data.destinations d
                ON (d.project_id,d.id)=(e.project_id,e.destination_id)
            WHERE e.project_id=p.id
		) totals
		WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
		  AND hookstride_data.key_scope_allowed(k.scopes, 'metrics:read')
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())`,
		digest[:],
	).Scan(&result.Project, &result.Events.Total, &result.Events.Delivered, &result.Events.Failed, &result.Events.Pending, &result.Events.Polling, &result.Events.HeldForCredits, &result.Events.ExpiredForCredits)
	if errors.Is(err, pgx.ErrNoRows) {
		return eventStats{}, errAuthorization
	}
	if httpTotal := result.Events.Total - result.Events.Polling; httpTotal > 0 {
		result.Events.SuccessRate = math.RoundToEven(10000*float64(result.Events.Delivered)/float64(httpTotal)) / 100
	}
	return result, err
}

func (s postgresStore) restrictedStats(ctx context.Context, digest [32]byte) (eventStats, error) {
	var result eventStats
	err := s.db.QueryRow(ctx, `SELECT * FROM hookstride_data.api_event_stats($1)`,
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
