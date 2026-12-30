, events AS (
    INSERT INTO hookstride_data.events
        (id, project_id, destination_id, source_id, event_type, payload, idempotency_key)
    SELECT i.event_id, r.project, r.destination, r.source, i.event_type, i.payload::jsonb, i.event_key
    FROM accepted i CROSS JOIN route r
    RETURNING id, project_id, destination_id, created_at
), queued AS (
    INSERT INTO hookstride_data.delivery_outbox (event_id, scope_project, scope_destination)
    SELECT id, project_id, destination_id FROM events RETURNING event_id
), charged AS (
    INSERT INTO hookstride_data.monthly_usage AS u (project_id, month, accepted)
    SELECT r.project, date_trunc('month', transaction_timestamp() AT TIME ZONE 'UTC')::date, q.n
    FROM route r CROSS JOIN (SELECT count(*) AS n FROM queued) q
    WHERE q.n > 0 AND (r.monthly_limit IS NULL OR q.n <= r.monthly_limit)
    ON CONFLICT (project_id, month) DO UPDATE SET accepted = u.accepted + excluded.accepted
    WHERE (SELECT monthly_limit FROM route) IS NULL
       OR u.accepted <= (SELECT monthly_limit FROM route) - excluded.accepted
    RETURNING project_id
)
SELECT i.response_id::text, e.created_at
FROM accepted i JOIN events e ON e.id = i.event_id JOIN charged c ON c.project_id = e.project_id
ORDER BY i.ord
