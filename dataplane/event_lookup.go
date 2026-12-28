package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"net/http"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
	"github.com/jackc/pgx/v5/pgxpool"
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
	var err error
	if productionHistory(db) {
		err = db.QueryRow(ctx, `SELECT authorized, record FROM hookstride_data.api_event_details($1,$2)`,
			digest[:], []pgtype.UUID{eventID}).Scan(&authorized, &record)
	} else {
		err = db.QueryRow(ctx, eventDetailSQL+`
SELECT EXISTS (SELECT 1 FROM authorized), (SELECT record FROM detail);`,
			digest[:], []pgtype.UUID{eventID}, false).Scan(&authorized, &record)
	}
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

func productionHistory(db eventDetailQuerier) bool {
	switch reader := db.(type) {
	case *pgxpool.Pool:
		return (postgresStore{reader}).productionAPI()
	case pgx.Tx:
		return reader.Conn().Config().User == productionAPILogin
	default:
		return false
	}
}
