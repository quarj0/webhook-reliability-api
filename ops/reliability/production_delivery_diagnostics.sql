-- Replace the all-zero project UUID. Run this single read-only query in a SQL editor or psql.
WITH parameters AS (
    SELECT '00000000-0000-0000-0000-000000000000'::uuid AS project_id, now() AS as_of
), work AS (
    SELECT e.id, e.status, e.attempt_count, e.created_at, e.delivered_at,
           e.next_attempt_at, e.delivery_lease_until,
           e.status = 'pending'
               AND (e.next_attempt_at IS NULL OR e.next_attempt_at <= p.as_of) AS ready,
           e.status = 'delivering'
               AND (e.delivery_lease_id IS NULL OR e.delivery_lease_until IS NULL
                    OR e.delivery_lease_until <= p.as_of) AS interrupted
    FROM parameters p
    JOIN webhooks_endpoint d ON d.project_id = p.project_id
    JOIN webhooks_event e ON e.endpoint_id = d.id
    WHERE e.status IN ('pending', 'delivering')
), exhausted AS (
    SELECT e.id, e.attempt_count, a.status_code AS latest_http_status,
           CASE
               WHEN e.delivered_at IS NOT NULL OR EXISTS (
                   SELECT 1 FROM webhooks_deliveryattempt receipt WHERE receipt.event_id = e.id
                   AND receipt.status_code BETWEEN 200 AND 299) THEN 'receiver_acknowledged'
               WHEN a.status_code BETWEEN 300 AND 599 THEN 'http_response'
               WHEN e.last_error IN ('Destination signing key unavailable.',
                   'Hookstride HTTP connection pool unavailable.',
                   'Hookstride delivery proxy connection failed.') THEN 'hookstride_infrastructure'
               WHEN e.last_error IN ('Destination URL validation failed.', 'Account is disabled.',
                   'Project is disabled.', 'Endpoint is disabled.',
                   'Destination delivery contract is invalid.',
                   'Destination blocked by delivery network policy.',
                   'Event type cannot be sent as an HTTP header.')
                   THEN 'destination_configuration_or_policy'
               WHEN e.last_error LIKE 'ProxyError%'
                   OR e.last_error = 'Delivery proxy did not establish a connection.'
                   THEN 'proxy_path_unconfirmed'
               ELSE 'transport_or_unknown'
           END AS classification,
           e.created_at, a.created_at AS last_attempt_at
    FROM parameters p
    JOIN webhooks_endpoint d ON d.project_id = p.project_id
    JOIN webhooks_event e ON e.endpoint_id = d.id
    LEFT JOIN LATERAL (
        SELECT status_code, created_at FROM webhooks_deliveryattempt
        WHERE event_id = e.id ORDER BY attempt_number DESC LIMIT 1
    ) a ON true
    WHERE e.status = 'failed' AND e.created_at BETWEEN p.as_of - interval '24 hours' AND p.as_of
)
SELECT jsonb_build_object(
    'as_of', p.as_of,
    'queue', (SELECT jsonb_build_object(
        'ready', count(*) FILTER (WHERE ready),
        'scheduled', count(*) FILTER (WHERE status = 'pending' AND NOT ready),
        'active', count(*) FILTER (WHERE status = 'delivering' AND NOT interrupted),
        'interrupted', count(*) FILTER (WHERE interrupted),
        'oldest_ready_at', min(coalesce(next_attempt_at, created_at)) FILTER (WHERE ready)
    ) FROM work),
    'failures_by_class', coalesce((
        SELECT jsonb_object_agg(classification, event_count)
        FROM (SELECT classification, count(*) AS event_count FROM exhausted GROUP BY 1) counts
    ), '{}'::jsonb),
    'failed_sample', coalesce((
        SELECT jsonb_agg(to_jsonb(f)) FROM (
            SELECT * FROM exhausted ORDER BY created_at DESC, id LIMIT 50
        ) f
    ), '[]'::jsonb),
    'interrupted_sample', coalesce((
        SELECT jsonb_agg(to_jsonb(s)) FROM (
            SELECT w.id, w.attempt_count, w.created_at, w.delivery_lease_until,
                   w.delivered_at IS NOT NULL OR EXISTS (
                       SELECT 1 FROM webhooks_deliveryattempt a
                       WHERE a.event_id = w.id AND a.status_code BETWEEN 200 AND 299
                   ) AS receiver_acknowledged
            FROM work w WHERE w.interrupted
            ORDER BY w.delivery_lease_until NULLS FIRST, w.created_at, w.id LIMIT 50
        ) s
    ), '[]'::jsonb)
) AS report FROM parameters p;
