package main

import (
	"context"
	"net/http"
	"strings"
	"time"
)

const maxDestinationObservability = 50

type destinationObservation struct {
	Destination               string                          `json:"destination"`
	Total                     int64                           `json:"total"`
	Delivered                 int64                           `json:"delivered"`
	Failed                    int64                           `json:"failed"`
	MeanResponseMS            *float64                        `json:"mean_receiver_response_ms"`
	QueueCount                *int                            `json:"queued_count"`
	QueueCapped               bool                            `json:"queued_count_capped"`
	OldestAge                 *float64                        `json:"oldest_queued_age_seconds"`
	CircuitState              *string                         `json:"circuit_state"`
	Concurrency               *int                            `json:"dispatch_concurrency"`
	DispatchPolicyObservation *destinationDispatchObservation `json:"dispatch_policy_observation"`
}
type destinationObservabilitySnapshot struct {
	Project    string                   `json:"project"`
	ObservedAt time.Time                `json:"observed_at"`
	Results    []destinationObservation `json:"results"`
}
type destinationObservabilityStore interface {
	destinationObservability(context.Context, [32]byte, string, []string, bool) (destinationObservabilitySnapshot, error)
}

func (a api) destinationObservability(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	q := r.URL.Query()
	ids := q["destination"]
	recovery := q["recovery"]
	if len(q) != 2 || len(ids) < 1 || len(ids) > maxDestinationObservability ||
		len(recovery) != 1 || (recovery[0] != "0" && recovery[0] != "1") {
		writeError(w, http.StatusBadRequest, "invalid destination observability filters")
		return
	}
	seen := map[string]bool{}
	for i, id := range ids {
		id = strings.ToLower(id)
		if !uuidPattern.MatchString(id) || seen[id] {
			writeError(w, http.StatusBadRequest, "unique destination UUIDs required")
			return
		}
		seen[id] = true
		ids[i] = id
	}
	if a.destinationObservabilityReader == nil {
		writeError(w, http.StatusServiceUnavailable, "destination observability unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	value, err := a.destinationObservabilityReader.destinationObservability(ctx, digest, strings.ToLower(r.Header.Get("X-Hookstride-Project")), ids, recovery[0] == "1")
	if err != nil {
		writeStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "private, no-store")
	writeJSON(w, http.StatusOK, value)
}

func (s postgresStore) destinationObservability(ctx context.Context, digest [32]byte, project string, ids []string, recovery bool) (destinationObservabilitySnapshot, error) {
	// A single scoped read. Basic metrics are for the retained 24-hour
	// acceptance cohort. Recovery state is included only when requested by
	// the trusted Django control plane after checking the existing plan gate.
	rows, err := s.db.Query(ctx, `
	    WITH authorized AS MATERIALIZED (
	        SELECT p.id,p.config_expires_at,to_jsonb(p)->>'delivery_authority_handoff_epoch' AS handoff,statement_timestamp() AS now_at
	        FROM hookstride_data.dashboard_read_keys k
	        JOIN hookstride_data.projects p ON p.id=k.project_id
	        WHERE k.digest=$1 AND p.id=$5::uuid AND p.active AND p.environment='production'
	          AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())
	    )
	    SELECT p.id::text,p.now_at,d.id::text,m.total,m.delivered,m.failed,m.response,
	           q.n,q.oldest,c.failures,c.open_until,c.probe_until,dispatch.concurrency,dispatch.evidence
	    FROM authorized p
	    CROSS JOIN unnest($2::text[]) AS req(id)
	    LEFT JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=req.id::uuid AND d.transport='http'
	    CROSS JOIN LATERAL (
	        SELECT count(*) AS total,count(*) FILTER (WHERE e.status='delivered') AS delivered,
	               count(*) FILTER (WHERE e.status='failed') AS failed,
		               round(sum(a.response_sum)/NULLIF(sum(a.response_count),0)/1000,2)::double precision AS response
	        FROM hookstride_data.events e
	        CROSS JOIN LATERAL (
	            SELECT sum(receiver_response_us)::numeric AS response_sum,
	                   count(receiver_response_us) AS response_count
	            FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id
	        ) a
	        WHERE e.project_id=d.project_id AND e.destination_id=d.id
	          AND e.created_at>=p.now_at-interval '24 hours' AND e.created_at<p.now_at
          AND e.status NOT IN ('held_for_credits','expired_for_credits')
	    ) m
	    LEFT JOIN hookstride_data.destination_circuits c ON $3 AND (c.project_id,c.destination_id)=(d.project_id,d.id)
	    LEFT JOIN hookstride_data.destination_dispatch_limits l ON $3 AND (l.project_id,l.destination_id)=(d.project_id,d.id)
	    `+destinationDispatchReadJoins+`
	    CROSS JOIN LATERAL (
	        SELECT count(*)::int n,min(e.created_at) oldest
	        FROM (
	            SELECT event_id FROM hookstride_data.delivery_outbox o
	            WHERE $3 AND o.scope_project=d.project_id AND o.scope_destination=d.id
	            ORDER BY o.available_at,o.event_id LIMIT $4
	        ) sample JOIN hookstride_data.events e ON e.id=sample.event_id AND e.project_id=d.project_id AND e.destination_id=d.id
	    ) q
	`, digest[:], ids, recovery, destinationHealthCountLimit+1, project)
	if err != nil {
		return destinationObservabilitySnapshot{}, err
	}
	defer rows.Close()
	result := destinationObservabilitySnapshot{Results: []destinationObservation{}}
	for rows.Next() {
		var id *string
		var item destinationObservation
		var count int
		var oldest, openUntil, probeUntil *time.Time
		var failures *int
		if err := rows.Scan(&result.Project, &result.ObservedAt, &id, &item.Total, &item.Delivered, &item.Failed,
			&item.MeanResponseMS, &count, &oldest, &failures, &openUntil, &probeUntil, &item.Concurrency, &item.DispatchPolicyObservation); err != nil {
			return destinationObservabilitySnapshot{}, err
		}
		if id == nil {
			continue
		} // No fabricated zero for an unpublished destination.
		item.Destination = *id
		if recovery {
			boundedCount := min(count, destinationHealthCountLimit)
			item.QueueCount = &boundedCount
			item.QueueCapped = count > destinationHealthCountLimit
			if !item.QueueCapped {
				item.OldestAge = queueAge(result.ObservedAt, oldest)
			}
			state := observedCircuitState(failures, openUntil, probeUntil, result.ObservedAt)
			item.CircuitState = &state
		}
		result.Results = append(result.Results, item)
	}
	if err := rows.Err(); err != nil {
		return destinationObservabilitySnapshot{}, err
	}
	if result.Project == "" {
		return destinationObservabilitySnapshot{}, errAuthorization
	}
	result.ObservedAt = result.ObservedAt.UTC()
	return result, nil
}
