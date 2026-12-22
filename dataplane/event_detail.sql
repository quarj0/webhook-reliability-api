WITH authorized AS (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
      AND hookstride_data.key_scope_allowed(
          k.scopes, CASE WHEN $3::boolean THEN 'events:export' ELSE 'events:read' END
      )
      AND (NOT $3::boolean OR (k.scopes IS NOT NULL AND EXISTS (
          SELECT 1 FROM hookstride_data.api_keys project_key
          WHERE project_key.digest = k.digest AND project_key.project_id = p.id
      )))
      AND (p.config_expires_at IS NULL OR p.config_expires_at > statement_timestamp())
      AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
), owned_event AS (
    SELECT e.*
    FROM hookstride_data.events e
    JOIN authorized p ON p.id = e.project_id
    WHERE e.id = ANY($2::uuid[])
), detail AS (
SELECT e.id, e.created_at, jsonb_build_object(
    'id', e.id,
    'endpoint', e.destination_id, 'source_id', e.source_id,
    'event_type', e.event_type,
    'status', CASE WHEN e.status='held_for_credits' AND e.credit_hold_expires_at<=clock_timestamp() THEN 'expired_for_credits' ELSE e.status END,
    'credit_hold_expires_at', e.credit_hold_expires_at,
    'transport', d.transport,
    'polling', polling.progress,
    'replayed_from', e.replayed_from,
    'auto_replayed_at', e.recovery_replayed_at,
    'idempotency_key', e.idempotency_key,
    'inbound_receipt', inbound.receipt,
    'payload', CASE WHEN e.status='held_for_credits' AND e.credit_hold_expires_at<=clock_timestamp() THEN 'null'::jsonb ELSE e.payload END,
    'attempt_count', COALESCE(history.attempt_count, 0),
    'last_http_status', (history.attempts -> 0 -> 'status_code'),
    'last_receiver_response_ms', (history.attempts -> 0 -> 'receiver_response_ms'),
    'last_error', COALESCE(history.attempts -> 0 ->> 'error', ''),
    'next_attempt_at', CASE WHEN e.status = 'pending' AND o.available_at > e.created_at THEN o.available_at END,
    'created_at', e.created_at,
    'delivered_at', history.delivered_at,
    'attempts', COALESCE(history.attempts, '[]'::jsonb)
) AS record
FROM owned_event e
JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
-- An inbound receipt ID is not an authority by itself. Join both project and
-- source, canonical UUID only, and require exactly one matching receipt.
LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object(
        'id', r.id, 'source_id', r.source_id, 'received_at', r.accepted_at,
        'route_count', r.routed, 'verified_provider', r.verified_provider,
        'verification_scheme', r.verification_scheme
    )) -> 0 AS receipt
    FROM hookstride_data.inbound_receipts r
    WHERE r.project_id=e.project_id AND r.source_id=e.source_id
      AND r.id=CASE WHEN e.idempotency_key ~ '^inbound:[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
          THEN substring(e.idempotency_key FROM 9)::uuid END
    HAVING count(*)=1 AND min(r.routed)>0
) inbound ON true
LEFT JOIN LATERAL (
    SELECT max(a.attempt_number) AS attempt_count,
           max(a.finished_at) FILTER (WHERE a.outcome = 'delivered') AS delivered_at,
           jsonb_agg(
               jsonb_build_object(
                   'attempt_number', a.attempt_number,
                   'status_code', a.http_status,
                    'duration_ms', a.dispatch_duration_us / 1000.0,
                   'observed_dns_ms', a.observed_dns_us / 1000.0,
                   'observed_connect_ms', a.observed_connect_us / 1000.0,
                   'observed_tls_ms', a.observed_tls_us / 1000.0,
                   'request_signing_protocol', a.request_signing_protocol,
                   'request_headers', COALESCE(a.request_header_evidence, '{}'::jsonb),
                   'response_headers', COALESCE(a.response_header_evidence, '{}'::jsonb),
                   'internal_pre_dispatch_ms', a.internal_pre_dispatch_us / 1000.0,
                   'due_wait_ms', a.due_wait_ms,
                   'receiver_response_ms', a.receiver_response_us / 1000.0,
                   'response_body', '',
                   'error', COALESCE(a.failure_type, ''),
                   'created_at', a.finished_at
               ) ORDER BY a.attempt_number DESC
           ) AS attempts
    FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
) history ON true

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
