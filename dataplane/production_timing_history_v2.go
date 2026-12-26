package main

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
)

// Deliberately not selected by the legacy HTTP adapter. Activation requires the
// reviewed forward SQL phase and immutable production readiness proof.
const timingHistoryBatchSize = 8

type timingHistoryRecord struct {
	id     pgtype.UUID
	record json.RawMessage
}

type timingHistoryBatchReader func(context.Context, [32]byte, []pgtype.UUID) ([]timingHistoryRecord, error)

func checkTimingHistoryContract(ctx context.Context, db eventDetailQuerier) error {
	var ready bool
	if err := db.QueryRow(ctx, "SELECT hookstride_data.api_contract_ready_v2()").Scan(&ready); err != nil || !ready {
		return errors.New("production timing/history authorization contract unavailable")
	}
	return nil
}

func queryTimingHistoryList(ctx context.Context, tx pgx.Tx, digest [32]byte, options eventListOptions) (eventListPage, error) {
	if err := ctx.Err(); err != nil {
		return eventListPage{}, err
	}
	var page eventListPage
	err := tx.QueryRow(ctx, `SELECT * FROM hookstride_data.api_event_list_v2($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)`,
		digest[:], options.status, options.eventType, options.endpoint, options.origin, options.search,
		options.eventID, options.httpStatus, options.from, options.until, options.limit, options.offset,
		options.export, options.sourceID, options.idempotencyKey).Scan(&page.Count, &page.Results)
	if errors.Is(err, pgx.ErrNoRows) {
		return eventListPage{}, errAuthorization
	}
	return page, err
}

func queryTimingHistoryBatch(ctx context.Context, tx pgx.Tx, digest [32]byte, ids []pgtype.UUID) ([]timingHistoryRecord, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if len(ids) == 0 || len(ids) > timingHistoryBatchSize {
		return nil, errors.New("invalid timing/history batch size")
	}
	rows, err := tx.Query(ctx, `SELECT event_id, record FROM hookstride_data.api_event_details_v2($1,$2)
	    WHERE record IS NOT NULL ORDER BY created_at DESC, event_id DESC`, digest[:], ids)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	result := make([]timingHistoryRecord, 0, len(ids))
	for rows.Next() {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		if len(result) >= len(ids) {
			return nil, errors.New("timing/history authorization cardinality changed")
		}
		var record timingHistoryRecord
		if err := rows.Scan(&record.id, &record.record); err != nil {
			return nil, err
		}
		result = append(result, record)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return result, ctx.Err()
}

func readTimingExportDetails(ctx context.Context, read timingHistoryBatchReader, digest [32]byte,
	summaries json.RawMessage, expected int, result *eventExport, budget *int) error {
	var identifiers []struct {
		ID pgtype.UUID `json:"id"`
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := json.Unmarshal(summaries, &identifiers); err != nil {
		return err
	}
	if expected < 0 || expected > 200 || len(identifiers) != expected || identifiers == nil {
		return errors.New("timing/history export identifier bound exceeded")
	}
	ids := make([]pgtype.UUID, len(identifiers))
	seen := make(map[pgtype.UUID]struct{}, len(ids))
	for i, item := range identifiers {
		if !item.ID.Valid || item.ID.Bytes == [16]byte{} {
			return errors.New("invalid timing/history export identifier")
		}
		if _, exists := seen[item.ID]; exists {
			return errors.New("duplicate timing/history export identifier")
		}
		seen[item.ID] = struct{}{}
		ids[i] = item.ID
	}
	for first := 0; first < len(ids); first += timingHistoryBatchSize {
		if err := ctx.Err(); err != nil {
			return err
		}
		if *budget <= 0 {
			result.Truncated = true
			return nil
		}
		batch := ids[first:min(first+timingHistoryBatchSize, len(ids))]
		records, err := read(ctx, digest, batch)
		if err != nil {
			return err
		}
		if err := ctx.Err(); err != nil {
			return err
		}
		if len(records) != len(batch) {
			return errors.New("timing/history export records no longer authorized")
		}
		// Verify *all* queried rows, even when the wire cap will truncate
		// before the end of this batch. Never return an unchecked batch prefix.
		for i, item := range records {
			var body struct {
				ID pgtype.UUID `json:"id"`
			}
			if item.id != batch[i] || json.Unmarshal(item.record, &body) != nil || body.ID != item.id {
				return errors.New("timing/history export scope or ordering changed")
			}
		}
		for _, item := range records {
			if err := ctx.Err(); err != nil {
				return err
			}
			more, err := appendExportRecord(result, budget, item.record)
			if err != nil || !more {
				return err
			}
		}
	}
	return nil
}

// This separate future adapter preserves the existing two-second caller budget,
// read-only repeatable snapshot, dashboard-only SQL export and strict wire cap.
// The existing exportEvents method and routes remain untouched.
func (s postgresStore) exportTimingV2(ctx context.Context, digest [32]byte, options eventListOptions, detailed bool) (eventExport, error) {
	if err := ctx.Err(); err != nil {
		return eventExport{}, err
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	if !s.productionAPI() {
		return eventExport{}, errAuthorization
	}
	options.limit, options.offset, options.export = 2000, 0, true
	if detailed {
		options.limit = 200
	}
	tx, err := s.db.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if err != nil {
		return eventExport{}, err
	}
	defer tx.Rollback(ctx)
	if err := checkTimingHistoryContract(ctx, tx); err != nil {
		return eventExport{}, err
	}
	page, err := queryTimingHistoryList(ctx, tx, digest, options)
	if err != nil {
		return eventExport{}, err
	}
	if page.Count < 0 || page.Count > options.limit+1 {
		return eventExport{}, errors.New("timing/history export count changed")
	}
	expected := int(min(page.Count, options.limit))
	result := eventExport{Results: make([]json.RawMessage, 0), Truncated: page.Count > options.limit}
	budget := maxExportRecordBytes
	if detailed {
		read := func(ctx context.Context, key [32]byte, ids []pgtype.UUID) ([]timingHistoryRecord, error) {
			return queryTimingHistoryBatch(ctx, tx, key, ids)
		}
		if err := readTimingExportDetails(ctx, read, digest, page.Results, expected, &result, &budget); err != nil {
			return eventExport{}, err
		}
	} else {
		var summaries []json.RawMessage
		if err := json.Unmarshal(page.Results, &summaries); err != nil || len(summaries) != expected || summaries == nil {
			return eventExport{}, errors.New("timing/history export summary count changed")
		}
		if err := appendExportSummaries(page.Results, &result, &budget); err != nil {
			return eventExport{}, err
		}
	}
	if err := ctx.Err(); err != nil {
		return eventExport{}, err
	}
	return result, tx.Commit(ctx)
}
