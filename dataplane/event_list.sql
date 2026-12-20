WITH authorized AS MATERIALIZED (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE k.digest = $1 AND octet_length($1) = 32
      AND $13::boolean IS NOT NULL AND $11::bigint BETWEEN 1 AND CASE WHEN $13::boolean THEN 2000 ELSE 200 END
      AND $12::bigint >= 0
      AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest = $1) = 1
      AND p.environment = 'production' AND p.active AND k.revoked_at IS NULL
      AND (session_user <> 'hookstride_prod_go_api' OR p.config_expires_at > statement_timestamp())
      AND hookstride_data.key_scope_allowed(k.scopes, 'events:read')
      AND (NOT $13::boolean OR EXISTS (
          SELECT 1 FROM hookstride_data.dashboard_read_keys d
          WHERE d.digest = k.digest AND d.project_id = p.id
      ))
      AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
      AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
), matching AS NOT MATERIALIZED (
    SELECT e.id,e.source_id, e.destination_id, e.replayed_from, e.event_type, e.idempotency_key, e.status, e.created_at
    FROM authorized p
    JOIN hookstride_data.events e ON e.project_id = p.id
    WHERE ($2::text = '' OR e.status = $2)
      AND ($3::text = '' OR e.event_type = $3)
      AND ($4::text = '' OR e.destination_id = NULLIF($4, '')::uuid)
      AND ($5::text = '' OR $5 = CASE WHEN e.source_id IS NOT NULL THEN 'incoming' WHEN e.replayed_from IS NOT NULL THEN 'replay' ELSE 'api' END)
      AND ($14::text = '' OR e.source_id = NULLIF($14,'')::uuid)
      AND ($15::text = '' OR e.idempotency_key = $15)
      AND (
          ($6::text = '' AND $7::text = '')
          OR e.idempotency_key = $6
          OR ($7::text <> '' AND (
              e.id = NULLIF($7, '')::uuid
              OR e.destination_id = NULLIF($7, '')::uuid
              OR e.source_id = NULLIF($7, '')::uuid
          ))
          OR ($7::text = '' AND (
              strpos(lower(e.event_type), lower($6)) > 0 OR EXISTS (
                  SELECT 1 FROM hookstride_data.destinations d
                  WHERE d.project_id = e.project_id AND d.id = e.destination_id
                    AND strpos(lower(d.name), lower($6)) > 0
              )
          ))
      )
      AND ($8::int = 0 OR EXISTS (
          SELECT 1 FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id AND a.http_status = $8
      ))
      AND ($9::timestamptz IS NULL OR e.created_at >= $9)
      AND ($10::timestamptz IS NULL OR e.created_at < $10)
), page AS (
    SELECT * FROM matching
    ORDER BY created_at DESC, id DESC
    LIMIT $11::bigint OFFSET $12::bigint
), results AS (
    SELECT jsonb_agg(
        jsonb_build_object(
            'id', e.id,
            'endpoint', e.destination_id, 'source_id', e.source_id,
            'replayed_from', e.replayed_from,
            'event_type', e.event_type,
            'idempotency_key', e.idempotency_key,
            'status', e.status,
            'attempt_count', COALESCE(last_attempt.attempt_number, 0),
            'last_error', COALESCE(last_attempt.failure_type, ''),
            'next_attempt_at', CASE WHEN e.status = 'pending' AND o.available_at > e.created_at THEN o.available_at END,
            'created_at', e.created_at,
            'delivered_at', CASE WHEN last_attempt.outcome = 'delivered' THEN last_attempt.finished_at END
        )
        ORDER BY e.created_at DESC, e.id DESC
    ) AS items
    FROM page e
    LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
    LEFT JOIN LATERAL (
        SELECT a.attempt_number, a.failure_type, a.outcome, a.finished_at
        FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
        ORDER BY a.attempt_number DESC LIMIT 1
    ) last_attempt ON true
)
SELECT (SELECT count(*) FROM (
           SELECT 1 FROM matching LIMIT CASE WHEN $13::boolean THEN $11::bigint + 1 END
       ) counted), COALESCE(results.items, '[]'::jsonb)
FROM authorized CROSS JOIN results;
