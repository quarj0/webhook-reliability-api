WITH route AS MATERIALIZED (
    SELECT p.id AS project, p.monthly_limit, d.id AS destination, c.id AS source
    FROM hookstride_data.projects p
    JOIN hookstride_data.inbound_source_configs c ON c.project_id = p.id AND c.id = $2
    JOIN hookstride_data.destinations d ON d.project_id = p.id AND d.id = $4
    WHERE p.id = $1 AND p.active AND p.config_expires_at > transaction_timestamp()
      AND c.config = $3 AND c.expires_at > transaction_timestamp() AND d.active AND d.transport = 'http'
    FOR SHARE OF p, c, d
), input AS MATERIALIZED (
    SELECT i.*, gen_random_uuid() AS event_id, gen_random_uuid() AS receipt_id
    FROM unnest($5::text[], $6::bytea[], $7::text[], $8::text[], $9::text[], $10::text[])
        WITH ORDINALITY AS i(receipt_key, fingerprint, event_type, payload, verified_provider, verification_scheme, ord)
), receipts AS (
    INSERT INTO hookstride_data.inbound_receipts
        (project_id, source_id, external_id, fingerprint, routed, id, verified_provider, verification_scheme)
    SELECT r.project, r.source, i.receipt_key, i.fingerprint, 1, i.receipt_id, NULLIF(i.verified_provider,''), NULLIF(i.verification_scheme,'')
    FROM input i CROSS JOIN route r
    ORDER BY i.receipt_key ON CONFLICT DO NOTHING RETURNING id
), accepted AS (
    SELECT i.*, i.receipt_id AS response_id, 'inbound:' || i.receipt_id AS event_key
    FROM input i JOIN receipts ON receipts.id = i.receipt_id
)
