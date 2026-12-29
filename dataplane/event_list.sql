WITH RECURSIVE authorized AS MATERIALIZED (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
      AND hookstride_data.key_scope_allowed(
          k.scopes, CASE WHEN $16::boolean THEN 'events:export' ELSE 'events:read' END
      )
      AND (NOT $16::boolean OR (k.scopes IS NOT NULL AND EXISTS (
          SELECT 1 FROM hookstride_data.api_keys project_key
          WHERE project_key.digest = k.digest AND project_key.project_id = p.id
      )))
      AND (NOT ($13::boolean OR $17::boolean) OR EXISTS (
          SELECT 1 FROM hookstride_data.dashboard_read_keys d
          WHERE d.digest = k.digest AND d.project_id = p.id
      ))
      AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
      AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
), resolved_replays(project_id,destination_id,id) AS (
    -- Each delivered replay proves its ancestors recovered, not its siblings.
    -- UNION deduplicates overlapping chains and terminates even on corrupt cycles.
    SELECT e.project_id, e.destination_id, e.replayed_from
    FROM authorized p
    JOIN hookstride_data.events e ON e.project_id = p.id
    WHERE e.status='delivered' AND e.replayed_from IS NOT NULL AND $18::boolean
    UNION
    SELECT e.project_id, e.destination_id, e.replayed_from
    FROM resolved_replays r
    JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=(r.project_id,r.destination_id,r.id)
    WHERE e.replayed_from IS NOT NULL
), matching AS NOT MATERIALIZED (
    SELECT e.id,e.project_id,e.source_id, e.destination_id, e.replayed_from, e.event_type, e.idempotency_key,
        CASE WHEN e.status='held_for_credits' AND e.credit_hold_expires_at<=statement_timestamp() THEN 'expired_for_credits' ELSE e.status END AS status,
        e.created_at, e.credit_hold_expires_at
    FROM authorized p
    JOIN hookstride_data.events e ON e.project_id = p.id
    WHERE ($2::text = '' OR ($2 NOT IN ('held_for_credits','expired_for_credits') AND e.status=$2)
          OR ($2='held_for_credits' AND e.status=$2 AND e.credit_hold_expires_at>statement_timestamp())
          OR ($2='expired_for_credits' AND (e.status=$2 OR (e.status='held_for_credits' AND e.credit_hold_expires_at<=statement_timestamp()))))
      AND (NOT $18::boolean OR (e.status='failed' AND EXISTS (
          SELECT 1 FROM hookstride_data.destinations d
          WHERE (d.project_id,d.id)=(e.project_id,e.destination_id) AND d.transport='http'
      ) AND NOT EXISTS (
          SELECT 1 FROM resolved_replays r
          WHERE (r.project_id,r.destination_id,r.id)=(e.project_id,e.destination_id,e.id)
      )))
      AND ($3::text = '' OR e.event_type = $3)
      AND ($4::text = '' OR e.destination_id = NULLIF($4, '')::uuid)
      AND ($5::text = '' OR $5 = CASE WHEN e.source_id IS NOT NULL THEN 'incoming' WHEN e.replayed_from IS NOT NULL THEN 'replay' ELSE 'api' END)
      AND ($14::text = '' OR e.source_id = NULLIF($14,'')::uuid)
      AND ($15::text = '' OR e.idempotency_key = $15)
      AND (
          ($6::text = '' AND $7::text = '')
          OR e.idempotency_key = $6
          OR EXISTS (SELECT 1 FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id
                     AND a.http_status=CASE WHEN $6 ~ '^[1-5][0-9]{2}$' THEN $6::int END)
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
          SELECT 1 FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id AND (a.http_status = $8
          OR ($8=-2 AND a.http_status BETWEEN 200 AND 299)
          OR ($8=-5 AND a.http_status BETWEEN 500 AND 599))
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
            'credit_hold_expires_at',e.credit_hold_expires_at,
            'transport', d.transport,
            'polling', polling.progress,
            'attempt_count', COALESCE(last_attempt.attempt_number, 0),
            'last_http_status', last_attempt.http_status,
            'last_receiver_response_ms', last_attempt.receiver_response_us / 1000.0,
            'last_error', COALESCE(last_attempt.failure_type, ''),
            'next_attempt_at', CASE WHEN e.status = 'pending' AND o.available_at > e.created_at THEN o.available_at END,
            'created_at', e.created_at,
            'delivered_at', CASE WHEN last_attempt.outcome = 'delivered' THEN last_attempt.finished_at END
        ) || CASE WHEN $17::boolean AND e.status NOT IN ('expired_for_credits','held_for_credits')
              AND preview.id IS NOT NULL AND octet_length(preview.payload::text)<=4096
              THEN jsonb_build_object('payload_preview',preview.payload)
              ELSE '{}'::jsonb END
        ORDER BY e.created_at DESC, e.id DESC
    ) AS items
    FROM page e
    LEFT JOIN hookstride_data.events preview ON $17::boolean AND (preview.project_id,preview.id)=(e.project_id,e.id)
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
    LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
    LEFT JOIN LATERAL (
        SELECT a.attempt_number, a.failure_type, a.outcome, a.finished_at, a.http_status, a.receiver_response_us
        FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
        ORDER BY a.attempt_number DESC LIMIT 1
    ) last_attempt ON true

LEFT JOIN LATERAL (
    SELECT jsonb_build_object(
        'position', i.position::text,
        'consumer_groups', count(c.id),
        'polled_groups', count(c.id) FILTER (WHERE c.delivered_position>=i.position),
        'acknowledged_groups', count(c.id) FILTER (WHERE (c.acknowledged_position>=i.position OR l.acknowledged_at IS NOT NULL)),
        'state', CASE
            WHEN count(c.id)=0 THEN 'no_consumers'
            WHEN count(c.id)=count(c.id) FILTER (WHERE (c.acknowledged_position>=i.position OR l.acknowledged_at IS NOT NULL))
                THEN 'acknowledged'
            WHEN count(c.id) FILTER (WHERE c.delivered_position>=i.position)>0 THEN 'polled'
            ELSE 'queued' END
    ) AS progress
    FROM hookstride_data.polling_items i
    LEFT JOIN hookstride_data.polling_consumers c
        ON (c.project_id,c.destination_id)=(i.project_id,i.destination_id)
    LEFT JOIN hookstride_data.polling_group_leases l
        ON (l.project_id,l.destination_id,l.consumer_id,l.position)=
           (i.project_id,i.destination_id,c.id,i.position)
    WHERE d.transport='polling'
      AND (i.project_id,i.destination_id,i.event_id)=(e.project_id,e.destination_id,e.id)
    GROUP BY i.position
) polling ON true
)
SELECT (SELECT count(*) FROM (
           SELECT 1 FROM matching LIMIT CASE WHEN $13::boolean THEN $11::bigint + 1 END
       ) counted), COALESCE(results.items, '[]'::jsonb)
FROM authorized CROSS JOIN results;
