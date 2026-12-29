package main

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"time"
)

type eventRateKey struct{}
type eventBudget struct {
	project string
	take    func(context.Context, string, int) (int, error)
}

// Charge attempted events, not just HTTP envelopes. This statement completes
// before the receipt transaction, which still independently checks credentials,
// ownership and funding. A retry costs traffic capacity but no extra event credit.
func (s postgresStore) takeWorkspaceEvents(ctx context.Context, project string, n int) (int, error) {
	if n < 1 || n > maxFanout {
		return 0, errors.New("invalid event count")
	}
	var delay int
	err := s.db.QueryRow(ctx, `
 WITH locked AS MATERIALIZED (
   SELECT r.workspace_id,r.next_at, interval '1 second'/r.events_per_second AS spacing
   FROM hookstride_data.workspace_event_rates r
   JOIN hookstride_data.workspace_intake_projects b USING (workspace_id)
   JOIN hookstride_data.projects p ON p.id=b.project_id
   WHERE p.id=$1::uuid AND p.active AND p.environment='production'
     AND p.event_rate_generation=p.config_generation
     AND p.config_expires_at > statement_timestamp()
   FOR UPDATE OF r
 ), tick AS MATERIALIZED (
   SELECT *,clock_timestamp() AS t FROM locked
 ), proposed AS MATERIALIZED (
   SELECT *,greatest(t,next_at)+spacing*$2::int AS due FROM tick
 ), accepted AS (
   UPDATE hookstride_data.workspace_event_rates r SET next_at=p.due
   FROM proposed p WHERE r.workspace_id=p.workspace_id AND p.due<=p.t+interval '5 seconds'
   RETURNING r.workspace_id
 )
 SELECT CASE WHEN EXISTS(SELECT FROM accepted) THEN 0
   ELSE greatest(1,ceil(extract(epoch FROM due-t))-5)::integer END FROM proposed
 `, project, n).Scan(&delay)
	return delay, err
}

func admitWorkspaceEvents(w http.ResponseWriter, r *http.Request, n int) bool {
	budget, ok := r.Context().Value(eventRateKey{}).(eventBudget)
	if !ok {
		return true
	}
	ctx, cancel := context.WithTimeout(r.Context(), time.Second)
	defer cancel()
	wait, err := budget.take(ctx, budget.project, n)
	if err != nil {
		markIntakeRejection(w, intakeRateUnconfirmed)
		w.Header().Set("Retry-After", "1")
		writeJSON(w, 503, map[string]string{"code": "RATE_CHECK_UNAVAILABLE", "detail": "Retry the same request."})
		return false
	}
	if wait > 0 {
		markIntakeRejection(w, intakeWorkspaceRate)
		w.Header().Set("Retry-After", strconv.Itoa(wait))
		writeJSON(w, 429, map[string]string{"code": "WORKSPACE_EVENT_RATE_LIMIT", "detail": "Workspace event rate exceeded. Retry the same request."})
		return false
	}
	return true
}
