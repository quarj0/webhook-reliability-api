package main

import (
	"context"
	"errors"
	"net/http"

	"github.com/jackc/pgx/v5"
)

func (a api) lookup(w http.ResponseWriter, r *http.Request) {
	digest, authorized := keyDigest(r)
	if !authorized {
		w.Header().Set("WWW-Authenticate", "Bearer")
		writeError(w, http.StatusUnauthorized, "invalid API key")
		return
	}
	id := r.PathValue("id")
	if !uuidPattern.MatchString(id) {
		writeError(w, http.StatusNotFound, "event not found")
		return
	}
	record, err := a.reads.lookup(r.Context(), digest, id)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, record)
}

func (s postgresStore) lookup(ctx context.Context, digest [32]byte, id string) (event, error) {
	var record event
	err := s.db.QueryRow(ctx, `
		SELECT e.id::text, e.destination_id::text, e.event_type, e.status
		FROM hookstride_data.api_keys k
		JOIN hookstride_data.projects p ON p.id = k.project_id
		JOIN hookstride_data.events e ON e.project_id = p.id
		WHERE k.digest = $1 AND e.id = $2::uuid AND p.active AND k.revoked_at IS NULL
		  AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
		  AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())`,
		digest[:], id).Scan(&record.ID, &record.Endpoint, &record.Type, &record.Status)
	if errors.Is(err, pgx.ErrNoRows) {
		return event{}, errNotFound
	}
	return record, err
}
