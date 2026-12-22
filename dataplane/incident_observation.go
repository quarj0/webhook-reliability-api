package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	incidentMaxEvents           = 5000
	incidentMaxAttempts         = 20000
	incidentMaxAttemptsPerEvent = 128
	incidentSettleSeconds       = 30
)

type incidentObservationReader interface {
	incidentObservation(context.Context, [32]byte, string, string, time.Time, int) (incidentObservationSnapshot, error)
}

type incidentObservationSnapshot struct {
	Project               string    `json:"project"`
	Destination           string    `json:"destination"`
	Kind                  string    `json:"kind"`
	WindowStart           time.Time `json:"window_start"`
	WindowEnd             time.Time `json:"window_end"`
	ObservedAt            time.Time `json:"observed_at"`
	ServedAt              time.Time `json:"served_at"`
	ObservationAgeMS      *int64    `json:"observation_age_ms"`
	Complete              bool      `json:"complete"`
	Reason                string    `json:"reason"`
	HTTPResponses         *int64    `json:"http_responses"`
	NonSuccessResponses   *int64    `json:"non_success_responses"`
	ReceiverTimingSamples *int64    `json:"receiver_timing_samples"`
	ReceiverP95US         *int64    `json:"receiver_p95_us"`
}

func (a api) incidentObservation(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	project := strings.ToLower(r.Header.Get("X-Hookstride-Project"))
	destination := strings.ToLower(r.PathValue("id"))
	q := r.URL.Query()
	if !uuidPattern.MatchString(destination) || len(q) != 2 || len(q["end"]) != 1 || len(q["window_seconds"]) != 1 {
		writeError(w, http.StatusBadRequest, "invalid incident observation scope or window")
		return
	}
	end, e1 := strconv.ParseInt(q.Get("end"), 10, 64)
	window, e2 := strconv.Atoi(q.Get("window_seconds"))
	if e1 != nil || e2 != nil || end <= 0 || end > 4102444800 || window < 60 || window > 3600 || window%60 != 0 || end%int64(window) != 0 ||
		q.Get("end") != strconv.FormatInt(end, 10) || q.Get("window_seconds") != strconv.Itoa(window) {
		writeError(w, http.StatusBadRequest, "invalid incident observation window")
		return
	}
	if a.incidentObservationReader == nil {
		writeError(w, http.StatusServiceUnavailable, "incident observation unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	result, err := a.incidentObservationReader.incidentObservation(ctx, digest, project, destination, time.Unix(end, 0).UTC(), window)
	if errors.Is(err, errDestination) {
		writeError(w, http.StatusNotFound, "destination not found")
		return
	}
	if err != nil {
		writeStoreError(w, err)
		return
	}
	result.ServedAt = time.Now().UTC()
	if !result.ServedAt.Before(result.ObservedAt) {
		age := result.ServedAt.Sub(result.ObservedAt).Milliseconds()
		result.ObservationAgeMS = &age
	}
	// Keep the private receipt cache policy; generic writeJSON replaces it.
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_ = json.NewEncoder(w).Encode(result)
}

func (s postgresStore) incidentObservation(ctx context.Context, digest [32]byte, project, destination string, end time.Time, window int) (incidentObservationSnapshot, error) {
	result := incidentObservationSnapshot{
		Kind: "http_response_attempt_outcomes_v1", WindowEnd: end,
		WindowStart: end.Add(-time.Duration(window) * time.Second),
	}
	if window < 60 || window > 3600 || window%60 != 0 || end.Nanosecond() != 0 || end.Unix()%int64(window) != 0 {
		return incidentObservationSnapshot{}, errAuthorization
	}
	// The candidate bound uses the existing scoped destination-event index,
	// including old accepted events whose later attempts fall in this window.
	// Never substitute a truncated sample, current queue gauge or acceptance cohort.
	// Retention preserves recent last attempts; if the requested window is not
	// strictly within current retention and closed/fresh limits, return no data.
	var scopedDestination *string
	var validWindow bool
	var events, attempts, perEventMax, invalid, responses, failed, timings int64
	var p95 *int64
	err := s.db.QueryRow(ctx, `
	WITH scope AS MATERIALIZED (
	    SELECT p.id, d.id AS destination_id, statement_timestamp() AS observed_at,
	        ($4::timestamptz<=statement_timestamp()-make_interval(secs=>$6::int)
	         AND $4::timestamptz>=statement_timestamp()-make_interval(secs=>2*$5::int)
	         AND $4::timestamptz-make_interval(secs=>$5::int)
	             >=statement_timestamp()-make_interval(days=>p.log_retention_days)) AS valid_window
	    FROM hookstride_data.dashboard_read_keys k
	    JOIN hookstride_data.projects p ON p.id=k.project_id
	    LEFT JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=$3::uuid
	        AND d.active AND d.transport='http'
	    WHERE k.digest=$1 AND p.id=$2::uuid AND p.active AND p.environment='production'
	        AND p.config_expires_at>statement_timestamp()
	), candidates AS MATERIALIZED (
	    SELECT e.id,e.created_at
	    FROM scope s JOIN hookstride_data.events e ON e.project_id=s.id AND e.destination_id=s.destination_id
	    WHERE s.valid_window AND e.created_at<$4::timestamptz
	    ORDER BY e.created_at DESC,e.id DESC LIMIT $7
	), candidate_count AS (SELECT count(*) AS n FROM candidates),
	attempt_sample AS MATERIALIZED (
	    SELECT c.id,c.created_at AS event_created_at,a.attempt_number,a.finished_at,a.outcome,a.http_status,a.receiver_response_us,a.failure_type
	    FROM candidates c CROSS JOIN LATERAL (
	        SELECT attempt_number,finished_at,outcome,http_status,receiver_response_us,failure_type
	        FROM hookstride_data.delivery_attempts a WHERE a.event_id=c.id
	        ORDER BY attempt_number LIMIT $8
	    ) a
	    WHERE (SELECT n FROM candidate_count)<$7 LIMIT $9
	), attempt_count AS (SELECT count(*) AS n FROM attempt_sample),
	per_event AS (SELECT coalesce(max(n),0)::bigint AS max_n FROM
	    (SELECT count(*) AS n FROM attempt_sample GROUP BY id) counts),
	window_rows AS MATERIALIZED (
	    SELECT * FROM attempt_sample WHERE finished_at >= $4::timestamptz-make_interval(secs=>$5::int)
	      AND finished_at < $4::timestamptz
	), measurements AS (
	    SELECT count(*) FILTER (
	        WHERE finished_at<event_created_at
	           OR (failure_type='receiver_http' AND http_status IS NULL)
	           OR (http_status IS NOT NULL AND (
	               http_status NOT BETWEEN 100 AND 599
	               OR ((http_status BETWEEN 200 AND 299) IS DISTINCT FROM (outcome='delivered'))
	               OR coalesce(failure_type,'') NOT IN ('','receiver_http')
	               OR (outcome='delivered' AND coalesce(failure_type,'')<>'')
	           ))
	           OR (receiver_response_us IS NOT NULL AND receiver_response_us<0)
	    ) AS invalid,
	    count(*) FILTER (WHERE http_status BETWEEN 100 AND 599) AS responses,
	    count(*) FILTER (WHERE http_status BETWEEN 100 AND 599 AND http_status NOT BETWEEN 200 AND 299) AS failed,
	    count(*) FILTER (WHERE http_status BETWEEN 100 AND 599 AND receiver_response_us>=0) AS timings,
	    percentile_disc(0.95) WITHIN GROUP (ORDER BY receiver_response_us)
	        FILTER (WHERE http_status BETWEEN 100 AND 599 AND receiver_response_us>=0) AS p95
	    FROM window_rows
	)
	SELECT s.id::text,s.destination_id::text,s.observed_at,s.valid_window,
	       c.n,a.n,pe.max_n,m.invalid,m.responses,m.failed,m.timings,m.p95
	FROM scope s CROSS JOIN candidate_count c CROSS JOIN attempt_count a
	CROSS JOIN per_event pe CROSS JOIN measurements m
	`, digest[:], project, destination, end, window, incidentSettleSeconds,
		incidentMaxEvents+1, incidentMaxAttemptsPerEvent+1, incidentMaxAttempts+1).Scan(
		&result.Project, &scopedDestination, &result.ObservedAt, &validWindow,
		&events, &attempts, &perEventMax, &invalid, &responses, &failed, &timings, &p95)
	if errors.Is(err, pgx.ErrNoRows) {
		return incidentObservationSnapshot{}, errAuthorization
	}
	if err != nil {
		return incidentObservationSnapshot{}, err
	}
	if scopedDestination == nil {
		return incidentObservationSnapshot{}, errDestination
	}
	result.Destination = *scopedDestination
	result.ObservedAt = result.ObservedAt.UTC()
	switch {
	case !validWindow:
		result.Reason = "window_unavailable"
	case events > incidentMaxEvents:
		result.Reason = "candidate_limit"
	case attempts > incidentMaxAttempts || perEventMax > incidentMaxAttemptsPerEvent:
		result.Reason = "attempt_limit"
	case invalid > 0:
		result.Reason = "invalid_http_evidence"
	default:
		result.Complete = true
		result.Reason = "complete"
		result.HTTPResponses = &responses
		result.NonSuccessResponses = &failed
		result.ReceiverTimingSamples = &timings
		if responses > 0 && timings == responses {
			result.ReceiverP95US = p95
		}
	}
	return result, nil
}
