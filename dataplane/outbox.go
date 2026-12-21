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
        WITH routes AS MATERIALIZED (
            SELECT input.endpoint,input.event_type,input.payload,d.transport
            FROM jsonb_to_recordset($2::jsonb) AS input(endpoint uuid,event_type text,payload jsonb)
            JOIN hookstride_data.destinations d ON d.project_id=$1::uuid AND d.id=input.endpoint AND d.active
            JOIN hookstride_data.projects p ON p.id=d.project_id
            WHERE d.transport='http' OR (d.transport='polling' AND p.environment='production' AND p.polling_admission_epoch IS NOT NULL)
        ), locked_streams AS MATERIALIZED (
            SELECT s.destination_id FROM hookstride_data.polling_streams s
            JOIN routes r ON r.endpoint=s.destination_id AND r.transport='polling'
            WHERE s.project_id=$1::uuid ORDER BY s.destination_id FOR UPDATE OF s
        ), inserted AS (
            INSERT INTO hookstride_data.events (
                project_id, destination_id, event_type, payload, replayed_from, idempotency_key, source_id
            )
            SELECT $1::uuid, endpoint, event_type, COALESCE(payload, 'null'::jsonb),
                   NULLIF($3, '')::uuid, NULLIF($4, ''), NULLIF($5, '')::uuid
            FROM routes r WHERE r.transport='http' OR (
                r.transport='polling' AND EXISTS (SELECT 1 FROM locked_streams s WHERE s.destination_id=r.endpoint)
            )
            RETURNING id, destination_id, event_type, status, replayed_from, created_at
        ), queued AS (
            INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination)
            SELECT i.id, $1::uuid, i.destination_id FROM inserted i
            JOIN routes r ON r.endpoint=i.destination_id WHERE r.transport='http'
            RETURNING event_id
        ), published AS MATERIALIZED (
            SELECT i.id AS event_id,hookstride_data.publish_polling_item($1::uuid,i.destination_id,i.id) AS position
            FROM inserted i JOIN routes r ON r.endpoint=i.destination_id WHERE r.transport='polling'
        ), accepted AS (
            SELECT event_id FROM queued UNION ALL SELECT event_id FROM published WHERE position>0
        )
        SELECT id::text, destination_id::text, event_type, status, replayed_from::text, created_at
        FROM inserted JOIN accepted ON event_id = id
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
