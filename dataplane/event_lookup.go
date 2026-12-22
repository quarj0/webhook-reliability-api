package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
)

//go:embed event_detail.sql
var eventDetailSQL string

func (a api) lookup(w http.ResponseWriter, r *http.Request) {
	digest, authorized := historyKeyDigest(r)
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
		if _, customerKey := keyDigest(r); customerKey && errors.Is(err, errAuthorization) {
			err = errNotFound
		}
		writeStoreError(w, err)
		return
	}
	// Preserve the raw JSON record (including its database observation time).
	w.Header().Set("X-Hookstride-Served-At", time.Now().UTC().Format(time.RFC3339Nano))
	writeJSON(w, http.StatusOK, record)
}

func (s postgresStore) lookup(ctx context.Context, digest [32]byte, id string) (json.RawMessage, error) {
	return queryEventDetail(ctx, s.db, digest, id)
}

type eventDetailQuerier interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

func queryEventDetail(ctx context.Context, db eventDetailQuerier, digest [32]byte, id string) (json.RawMessage, error) {
	var eventID pgtype.UUID
	if err := eventID.Scan(id); err != nil {
		return nil, errNotFound
	}
	var record json.RawMessage
	var authorized bool
	err := db.QueryRow(ctx, eventDetailSQL+`
SELECT EXISTS (SELECT 1 FROM authorized), (SELECT record FROM detail);`,
		digest[:], []pgtype.UUID{eventID}, false).Scan(&authorized, &record)
	if err != nil {
		return nil, err
	}
	if !authorized {
		return nil, errAuthorization
	}
	if record == nil {
		return nil, errNotFound
	}
	return record, nil
}
