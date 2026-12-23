package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
)

const maxExportRecordBytes = 2*1024*1024 - 1024

type eventExport struct {
	Results   []json.RawMessage `json:"results"`
	Truncated bool              `json:"truncated"`
}

func (a api) exportHistory(w http.ResponseWriter, r *http.Request) {
	a.exportForAudience(w, r, false)
}

func (a api) exportProjectHistory(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		w.Header().Set("Allow", http.MethodGet)
		writeError(w, http.StatusMethodNotAllowed, "Use GET for export")
		return
	}
	a.exportForAudience(w, r, true)
}

func (a api) exportForAudience(w http.ResponseWriter, r *http.Request, projectKey bool) {
	w.Header().Set("Cache-Control", "no-store")
	digest, ok := dashboardHistoryKeyDigest(r)
	if projectKey {
		digest, ok = keyDigest(r)
	}
	if !ok {
		writeStoreError(w, errAuthorization)
		return
	}
	query := r.URL.Query()
	format := query.Get("export_type")
	if format != "csv" && format != "json" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"export_type": "Choose csv or json."})
		return
	}
	options, invalid := parseEventList(query)
	if invalid != nil {
		writeJSON(w, http.StatusBadRequest, invalid)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	options.projectExport = projectKey
	result, err := a.reads.exportEvents(ctx, digest, options, format == "json")
	if err != nil {
		writeStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func (s postgresStore) exportEvents(ctx context.Context, digest [32]byte, options eventListOptions, detailed bool) (eventExport, error) {
	options.limit, options.offset = 2000, 0
	options.export = !options.projectExport
	if detailed {
		options.limit = 200
	}
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if err != nil {
		return eventExport{}, err
	}
	defer tx.Rollback(ctx)
	page, err := queryEventList(ctx, tx, digest, options)
	if err != nil {
		return eventExport{}, err
	}
	result := eventExport{Results: make([]json.RawMessage, 0), Truncated: page.Count > options.limit}
	budget := maxExportRecordBytes
	if detailed && page.Count > 0 {
		if err := readExportDetails(ctx, tx, digest, page.Results, &result, &budget, options.projectExport); err != nil {
			return eventExport{}, err
		}
	} else if err := appendExportSummaries(page.Results, &result, &budget); err != nil {
		return eventExport{}, err
	}
	return result, tx.Commit(ctx)
}

func appendExportSummaries(data json.RawMessage, result *eventExport, budget *int) error {
	var records []json.RawMessage
	if err := json.Unmarshal(data, &records); err != nil {
		return err
	}
	for _, record := range records {
		more, err := appendExportRecord(result, budget, record)
		if err != nil || !more {
			return err
		}
	}
	return nil
}

func readExportDetails(ctx context.Context, tx pgx.Tx, digest [32]byte, summaries json.RawMessage, result *eventExport, budget *int, projectKey bool) error {
	var identifiers []struct {
		ID pgtype.UUID `json:"id"`
	}
	if err := json.Unmarshal(summaries, &identifiers); err != nil {
		return err
	}
	ids := make([]pgtype.UUID, len(identifiers))
	for i, item := range identifiers {
		ids[i] = item.ID
	}
	// Do not pre-adjudicate every potentially large history payload when the
	// caller can use only a bounded export. The page order is already stable
	// in this repeatable-read transaction.
	const detailBatch = 4
	for start := 0; start < len(ids); start += detailBatch {
		end := min(start+detailBatch, len(ids))
		rows, err := tx.Query(ctx, eventDetailSQL+`
SELECT record FROM detail ORDER BY created_at DESC, id DESC;`, digest[:], ids[start:end], projectKey)
		if err != nil {
			return err
		}
		count := 0
		for rows.Next() {
			var record json.RawMessage
			if err := rows.Scan(&record); err != nil {
				rows.Close()
				return err
			}
			count++
			more, err := appendExportRecord(result, budget, record)
			if err != nil || !more {
				rows.Close()
				return err
			}
		}
		err = rows.Err()
		rows.Close()
		if err != nil {
			return err
		}
		if count != end-start {
			return errors.New("export records no longer authorized")
		}
	}
	return nil
}

func appendExportRecord(result *eventExport, budget *int, record json.RawMessage) (bool, error) {
	encoded, err := json.Marshal(record)
	if err != nil {
		return false, err
	}
	if len(encoded)+1 > *budget {
		result.Truncated = true
		return false, nil
	}
	*budget -= len(encoded) + 1
	result.Results = append(result.Results, json.RawMessage(encoded))
	return true, nil
}
