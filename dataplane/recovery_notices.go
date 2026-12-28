package main

import (
	"context"
	"net/http"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
)

const recoveryNoticeLimit = 100

type recoveryNotice struct {
	Sequence    int64     `json:"sequence"`
	Destination string    `json:"destination"`
	Kind        string    `json:"kind"`
	ObservedAt  time.Time `json:"observed_at"`
	EventID     *string   `json:"event_id,omitempty"`
	Generation  *int64    `json:"generation,omitempty"`
	HTTPStatus  *int16    `json:"http_status,omitempty"`
}
type recoveryNoticePage struct {
	Project   string           `json:"project"`
	HighWater int64            `json:"high_water"`
	Results   []recoveryNotice `json:"results"`
}
type recoveryNoticeStore interface {
	recoveryNotices(context.Context, [32]byte, int64) (recoveryNoticePage, error)
}

func appendRecoveryNotice(ctx context.Context, tx pgx.Tx, permit *circuitPermit, generation int64, kind string) error {
	return appendDeliveryNotice(ctx, tx, permit.project, permit.destination, &generation, kind, nil)
}

func appendDeliveryNotice(ctx context.Context, tx pgx.Tx, project, destination string, generation *int64, kind string, eventID *string) error {
	_, err := tx.Exec(ctx, `
 WITH next AS (
   INSERT INTO hookstride_data.recovery_notice_sequences AS seq(project_id,last_sequence)
   VALUES($1::uuid,1)
   ON CONFLICT(project_id) DO UPDATE SET last_sequence=seq.last_sequence+1
   RETURNING last_sequence
 )
 INSERT INTO hookstride_data.recovery_notices(project_id,sequence,destination_id,generation,kind,event_id)
 SELECT $1::uuid,last_sequence,$2::uuid,$3,$4,$5::uuid FROM next`, project, destination, generation, kind, eventID)
	return err
}

func (a api) recoveryNoticeHistory(w http.ResponseWriter, r *http.Request) {
	digest, ok := dashboardHistoryKeyDigest(r)
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	after := int64(0)
	values := r.URL.Query()
	if len(values) > 0 {
		raw := values["after"]
		if len(values) != 1 || len(raw) != 1 {
			writeError(w, http.StatusBadRequest, "invalid recovery cursor")
			return
		}
		value, err := strconv.ParseInt(raw[0], 10, 64)
		if err != nil || value < 0 {
			writeError(w, http.StatusBadRequest, "invalid recovery cursor")
			return
		}
		after = value
	}
	if a.recoveryNoticeReader == nil {
		writeError(w, http.StatusServiceUnavailable, "recovery history unavailable")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	page, err := a.recoveryNoticeReader.recoveryNotices(ctx, digest, after)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, page)
}

func (s postgresStore) recoveryNotices(ctx context.Context, digest [32]byte, after int64) (recoveryNoticePage, error) {
	result := recoveryNoticePage{Results: []recoveryNotice{}}
	query := `
 WITH authorized AS MATERIALIZED (
   SELECT p.id FROM hookstride_data.dashboard_read_keys k
   JOIN hookstride_data.projects p ON p.id=k.project_id
   WHERE k.digest=$1 AND p.active
     AND (p.config_expires_at IS NULL OR p.config_expires_at>statement_timestamp())
 )
 SELECT p.id::text,COALESCE(s.last_sequence,0),n.sequence,n.destination_id::text,n.kind,n.observed_at,n.event_id::text,n.generation,n.terminal_http_status
 FROM authorized p
 LEFT JOIN hookstride_data.recovery_notice_sequences s ON s.project_id=p.id
 LEFT JOIN LATERAL (
   SELECT sequence,destination_id,kind,observed_at,event_id,generation,terminal_http_status
   FROM hookstride_data.recovery_notices
   WHERE project_id=p.id AND sequence>$2
   ORDER BY sequence LIMIT $3
 ) n ON true
 ORDER BY n.sequence`
	if s.productionAPI() {
		query = `SELECT * FROM hookstride_data.api_recovery_notices($1,$2,$3)`
	}
	rows, err := s.db.Query(ctx, query, digest[:], after, recoveryNoticeLimit)
	if err != nil {
		return result, err
	}
	defer rows.Close()
	for rows.Next() {
		var sequence, generation *int64
		var httpStatus *int16
		var destination, kind, eventID *string
		var observed *time.Time
		if err := rows.Scan(&result.Project, &result.HighWater, &sequence, &destination, &kind, &observed, &eventID, &generation, &httpStatus); err != nil {
			return recoveryNoticePage{}, err
		}
		if sequence != nil {
			result.Results = append(result.Results, recoveryNotice{
				Sequence: *sequence, Destination: *destination, Kind: *kind,
				ObservedAt: observed.UTC(), EventID: eventID, Generation: generation, HTTPStatus: httpStatus,
			})
		}
	}
	if err := rows.Err(); err != nil {
		return recoveryNoticePage{}, err
	}
	if result.Project == "" {
		return recoveryNoticePage{}, errAuthorization
	}
	return result, nil
}
