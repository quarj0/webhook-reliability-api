WITH authorized AS (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE k.digest = $1 AND octet_length($1) = 32
      AND cardinality($2::uuid[]) BETWEEN 1 AND 200
      AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest = $1) = 1
      AND p.environment = 'production' AND p.active AND k.revoked_at IS NULL
      AND (session_user <> 'hookstride_prod_go_api' OR p.config_expires_at > statement_timestamp())
      AND hookstride_data.key_scope_allowed(k.scopes, 'events:read')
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
    'status', e.status,
    'replayed_from', e.replayed_from,
    'auto_replayed_at', e.recovery_replayed_at,
    'idempotency_key', e.idempotency_key,
    'payload', e.payload,
    'attempt_count', COALESCE(history.attempt_count, 0),
    'last_error', COALESCE(history.attempts -> 0 ->> 'error', ''),
    'next_attempt_at', CASE WHEN e.status = 'pending' AND o.available_at > e.created_at THEN o.available_at END,
    'created_at', e.created_at,
    'delivered_at', history.delivered_at,
    'attempts', COALESCE(history.attempts, '[]'::jsonb)
) AS record
FROM owned_event e
LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
LEFT JOIN LATERAL (
    SELECT max(a.attempt_number) AS attempt_count,
           max(a.finished_at) FILTER (WHERE a.outcome = 'delivered') AS delivered_at,
           jsonb_agg(
               jsonb_build_object(
                   'attempt_number', a.attempt_number,
                   'status_code', a.http_status,
                   'duration_ms', NULL,
                   'internal_pre_dispatch_ms', a.internal_pre_dispatch_us / 1000,
                   'due_wait_ms', a.due_wait_ms,
                   'receiver_response_ms', a.receiver_response_us / 1000,
                   'response_body', '',
                   'error', COALESCE(a.failure_type, ''),
                   'created_at', a.finished_at
               ) ORDER BY a.attempt_number DESC
           ) AS attempts
    FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
) history ON true
)
