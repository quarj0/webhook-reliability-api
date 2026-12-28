WITH route AS MATERIALIZED (
    SELECT p.id AS project, p.monthly_limit, d.id AS destination, NULL::uuid AS source
    FROM hookstride_data.api_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    JOIN hookstride_data.destinations d ON d.project_id = p.id AND d.id = $2
    WHERE k.digest = $1 AND k.revoked_at IS NULL AND p.active AND d.active AND d.transport = 'http'
      AND hookstride_data.key_scope_allowed(k.scopes, 'events:write')
      AND (k.expires_at IS NULL OR k.expires_at > transaction_timestamp())
      AND (p.config_expires_at IS NULL OR p.config_expires_at > transaction_timestamp())
    FOR SHARE OF k, p, d
), input AS MATERIALIZED (
    SELECT i.*, gen_random_uuid() AS event_id
    FROM unnest($3::text[], $4::bytea[], $5::text[], $6::text[])
        WITH ORDINALITY AS i(receipt_key, fingerprint, event_type, payload, ord)
), receipts AS (
    INSERT INTO hookstride_data.acceptance_receipts
        (project_id, scope, idempotency_key, fingerprint, result)
    SELECT r.project, r.destination::text, i.receipt_key, i.fingerprint,
        jsonb_build_array(jsonb_build_object('id', i.event_id, 'endpoint', r.destination,
            'event_type', i.event_type, 'status', 'pending'))
    FROM input i CROSS JOIN route r WHERE i.receipt_key <> ''
    ORDER BY i.receipt_key ON CONFLICT DO NOTHING
    RETURNING result->0->>'id' AS id
), accepted AS (
    SELECT i.*, i.event_id AS response_id, NULLIF(i.receipt_key, '') AS event_key
    FROM input i WHERE i.receipt_key = '' OR i.event_id::text IN (SELECT id FROM receipts)
)
