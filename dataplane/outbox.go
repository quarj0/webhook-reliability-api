package main

import (
	"context"
	"encoding/json"
	"fmt"

	"github.com/jackc/pgx/v5"
)

func writeOutbox(ctx context.Context, tx pgx.Tx, project string, items []delivery, input acceptance) ([]event, error) {
	data, err := json.Marshal(items)
	if err != nil {
		return nil, err
	}
	rows, err := tx.Query(ctx, `
		WITH inserted AS (
		    INSERT INTO hookstride_data.events (
		        project_id, destination_id, event_type, payload, replayed_from, idempotency_key, source_id
		    )
		    SELECT $1::uuid, endpoint, event_type, COALESCE(payload, 'null'::jsonb),
		           NULLIF($3, '')::uuid, NULLIF($4, ''), NULLIF($5, '')::uuid
		    FROM jsonb_to_recordset($2::jsonb) AS d(endpoint uuid, event_type text, payload jsonb)
		    RETURNING id, destination_id, event_type, status, replayed_from, created_at
		), queued AS (
		    INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination)
		    SELECT id, $1::uuid, destination_id FROM inserted
		    RETURNING event_id
		)
		SELECT id::text, destination_id::text, event_type, status, replayed_from::text, created_at
		FROM inserted JOIN queued ON event_id = id
		ORDER BY destination_id`, project, data, input.ReplayedFrom, input.Key, input.SourceID)
	if err != nil {
		return nil, err
	}
	accepted, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (event, error) {
		var record event
		err := row.Scan(&record.ID, &record.Endpoint, &record.Type, &record.Status, &record.ReplayedFrom, &record.createdAt)
		return record, err
	})
	if err != nil {
		return nil, err
	}
	if len(accepted) != len(items) {
		return nil, fmt.Errorf("incomplete durable enqueue")
	}
	if input.WithDetail {
		accepted[0].payload = items[0].Payload
	}
	return accepted, nil
}
