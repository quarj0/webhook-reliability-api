package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const destinationHealthCountLimit = 10000

type destinationHealthStore interface {
	destinationHealth(context.Context,[32]byte,string)(destinationHealthSnapshot,error)
}

type destinationHealthSnapshot struct {
	Project string `json:"project"`
	Destination string `json:"destination"`
	ObservedAt time.Time `json:"observed_at"`
	Active bool `json:"active"`
	CircuitState string `json:"circuit_state"`
	ConsecutiveFailures *int `json:"consecutive_failures"`
	CircuitOpenUntil *time.Time `json:"circuit_open_until"`
	ProbeUntil *time.Time `json:"probe_until"`
	DispatchBlockedUntil *time.Time `json:"dispatch_blocked_until"`
	DispatchConcurrency *int `json:"dispatch_concurrency"`
	DispatchPolicyObservation *destinationDispatchObservation `json:"dispatch_policy_observation"`
	QueuedCount int `json:"queued_count"`
	QueuedCountCapped bool `json:"queued_count_capped"`
	EarliestQueueAvailability *time.Time `json:"earliest_queue_availability_at"`
}

func (a api) destinationHealth(w http.ResponseWriter,r *http.Request) {
	// Only the private dashboard read credential can use this route.
	digest,ok:=dashboardHistoryKeyDigest(r)
	if !ok {writeStoreError(w,errAuthorization);return}
	id:=strings.ToLower(r.PathValue("id"))
	if !uuidPattern.MatchString(id) {writeError(w,http.StatusBadRequest,"invalid destination ID");return}
	if a.destinationHealthReader==nil {writeError(w,http.StatusServiceUnavailable,"destination health unavailable");return}
	ctx,cancel:=context.WithTimeout(r.Context(),2*time.Second)
	defer cancel()
	snapshot,err:=a.destinationHealthReader.destinationHealth(ctx,digest,id)
	if errors.Is(err,errDestination) {writeError(w,http.StatusNotFound,"destination not found");return}
	if err!=nil {writeStoreError(w,err);return}
	writeJSON(w,http.StatusOK,snapshot)
}

func (s postgresStore) destinationHealth(ctx context.Context,digest [32]byte,id string)(destinationHealthSnapshot,error) {
	var result destinationHealthSnapshot
	var destination *string
	var active *bool
	var count int
	// Scope authorization, configuration and health to one MVCC snapshot.
	// The queue read is bounded using the existing scope/due index. Include
	// live leases: this is outstanding outbox work, not just pending status.
	err:=s.db.QueryRow(ctx,`
		WITH authorized AS MATERIALIZED (
		    SELECT p.id,p.config_expires_at,to_jsonb(p)->>'delivery_authority_handoff_epoch' AS handoff,statement_timestamp() AS now_at FROM hookstride_data.dashboard_read_keys k
		    JOIN hookstride_data.projects p ON p.id=k.project_id
		    WHERE k.digest=$1 AND p.active AND p.environment='production'
		      AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())
		)
		SELECT p.id::text,d.id::text,d.active,p.now_at,
		       c.failures,c.open_until,c.probe_until,l.blocked_until,dispatch.concurrency,dispatch.evidence,
		       q.n,q.earliest
		FROM authorized p
		LEFT JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=$2::uuid
		LEFT JOIN hookstride_data.destination_circuits c ON (c.project_id,c.destination_id)=(d.project_id,d.id)
		LEFT JOIN hookstride_data.destination_dispatch_limits l ON (l.project_id,l.destination_id)=(d.project_id,d.id)
		`+destinationDispatchReadJoins+`
		CROSS JOIN LATERAL (
		    SELECT count(*)::int n,min(available_at) earliest FROM (
		        SELECT available_at FROM hookstride_data.delivery_outbox o
		        WHERE o.scope_project=d.project_id AND o.scope_destination=d.id
		        ORDER BY available_at,event_id LIMIT $3
		    ) sample
		) q`,digest[:],id,destinationHealthCountLimit+1).Scan(
		&result.Project,&destination,&active,&result.ObservedAt,
		&result.ConsecutiveFailures,&result.CircuitOpenUntil,&result.ProbeUntil,&result.DispatchBlockedUntil,&result.DispatchConcurrency,&result.DispatchPolicyObservation,
		&count,&result.EarliestQueueAvailability)
	if errors.Is(err,pgx.ErrNoRows) {return destinationHealthSnapshot{},errAuthorization}
	if err!=nil {return destinationHealthSnapshot{},err}
	if destination==nil || active==nil {return destinationHealthSnapshot{},errDestination}
	result.Destination=*destination
	result.Active=*active
	result.ObservedAt=result.ObservedAt.UTC()
	result.QueuedCount=min(count,destinationHealthCountLimit)
	result.QueuedCountCapped=count>destinationHealthCountLimit
	// Circuit state is an observation, never a synthetic health probe.
	// Pausing is a separate configuration field and takes UI precedence.
	result.CircuitState=observedCircuitState(result.ConsecutiveFailures,result.CircuitOpenUntil,result.ProbeUntil,result.ObservedAt)
	return result,nil
}

func observedCircuitState(failures *int,openUntil,probeUntil *time.Time,now time.Time) string {
	if failures!=nil {
		switch {
		case probeUntil!=nil && probeUntil.After(now):
			return "probe_in_progress"
		case openUntil!=nil && openUntil.After(now):
			return "open"
		case openUntil!=nil:
			return "half_open_ready"
		case *failures>0:
			return "degraded"
		default:
			return "closed"
		}
	}
	return "not_observed"
}
