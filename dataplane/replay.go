package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"net/http"
	"strings"

	"github.com/jackc/pgx/v5"
)

var errNotReplayable = errors.New("Only delivered or failed events can be replayed.")

func (a api) replay(w http.ResponseWriter, r *http.Request) {
	digest, key, ok := authorizeIntake(w, r, false)
	if !ok {
		return
	}
	source := strings.ToLower(r.PathValue("id"))
	if !uuidPattern.MatchString(source) {
		writeStoreError(w, errNotFound)
		return
	}
	scope := "replay:" + source
	accepted, duplicate, err := a.writes.accept(r.Context(), digest, acceptance{
		Scope: scope, Key: key, Fingerprint: sha256.Sum256([]byte(scope)), ReplayedFrom: source,
		WithDetail: true,
	})
	if err != nil {
		writeStoreError(w, err)
		return
	}
	status := http.StatusCreated
	if duplicate {
		status = http.StatusOK
	}
	writeJSON(w, status, accepted[0].submissionRecord(key))
}

func readReplaySource(ctx context.Context, tx pgx.Tx, project, source string, failedOnly bool) (delivery, error) {
	var item delivery
	var status, transport string
	err := tx.QueryRow(ctx, `
		SELECT e.destination_id::text,e.event_type,
            CASE WHEN hookstride_data.bounded_payload_text_size(e.payload,1048576) IS NOT NULL
                 THEN e.payload END,e.status,d.transport
        FROM hookstride_data.events e JOIN hookstride_data.destinations d
            ON (d.project_id,d.id)=(e.project_id,e.destination_id)
        WHERE e.project_id = $1::uuid AND e.id = $2::uuid FOR SHARE OF e,d`,
		project, source).Scan(&item.Endpoint, &item.Type, &item.Payload, &status, &transport)
	if errors.Is(err, pgx.ErrNoRows) {
		return delivery{}, errNotFound
	}
	if err != nil {
		return delivery{}, err
	}
	if transport != "http" || (failedOnly && status != "failed") || (status != "delivered" && status != "failed") {
		return delivery{}, errNotReplayable
	}
	if item.Payload == nil {
		return delivery{}, errStoredPayloadBudget
	}
	return item, nil
}
