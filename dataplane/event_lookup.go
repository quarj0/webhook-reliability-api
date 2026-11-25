package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"net/http"

	"github.com/jackc/pgx/v5"
)

//go:embed event_detail.sql
var eventDetailSQL string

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

func (s postgresStore) lookup(ctx context.Context, digest [32]byte, id string) (json.RawMessage, error) {
	var record json.RawMessage
	err := s.db.QueryRow(ctx, eventDetailSQL, digest[:], id).Scan(&record)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, errNotFound
	}
	return record, err
}
