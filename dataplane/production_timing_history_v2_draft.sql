-- Review-only exact additive timing contract: not included in bootstrap or runtime init.
-- Install only in a separately authorized, locked forward-schema phase.
ALTER TABLE hookstride_data.delivery_attempts
    ADD COLUMN dispatch_duration_us bigint CHECK (dispatch_duration_us >= 0),
    ADD COLUMN observed_dns_us bigint CHECK (observed_dns_us >= 0),
    ADD COLUMN observed_connect_us bigint CHECK (observed_connect_us >= 0),
    ADD COLUMN observed_tls_us bigint CHECK (observed_tls_us >= 0);
CREATE FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[])
RETURNS TABLE(authorized boolean, record jsonb, created_at timestamptz, event_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
WITH authorized AS (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE session_user = 'hookstride_prod_go_api' AND k.digest = $1 AND octet_length($1) = 32
      AND cardinality($2::uuid[]) BETWEEN 1 AND 200
      AND CASE WHEN array_ndims($2)=1 THEN array_position($2,NULL::uuid) IS NULL ELSE false END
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
    AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
LEFT JOIN LATERAL (
    SELECT max(a.attempt_number) AS attempt_count,
           (SELECT max(previous.finished_at) FROM hookstride_data.delivery_attempts previous
            WHERE previous.event_id=e.id AND previous.outcome='delivered') AS delivered_at,
           jsonb_agg(
               jsonb_build_object(
                   'attempt_number', a.attempt_number,
                   'status_code', CASE WHEN a.http_status BETWEEN 100 AND 599 THEN a.http_status END,
                   'duration_ms', a.dispatch_duration_us / 1000.0,
                   'observed_dns_ms', a.observed_dns_us / 1000.0,
                   'observed_connect_ms', a.observed_connect_us / 1000.0,
                   'observed_tls_ms', a.observed_tls_us / 1000.0,
                   'internal_pre_dispatch_ms', a.internal_pre_dispatch_us / 1000,
                   'due_wait_ms', a.due_wait_ms,
                   'receiver_response_ms', a.receiver_response_us / 1000,
                   'response_body', '',
                   'error', CASE WHEN a.failure_type IS NULL OR a.failure_type='' THEN '' WHEN a.failure_type IN ('destination_concurrency','circuit_open','auto_replay_unavailable','auto_replay_policy_changed','auto_replay_expired','destination_config_unavailable','invalid_payload_contract','proxy_unavailable','proxy_tunnel_unconfirmed','network_policy','receiver_http','transport_or_unknown') THEN a.failure_type ELSE 'unknown' END,
                   'created_at', a.finished_at
               ) ORDER BY a.attempt_number DESC
           ) AS attempts
    FROM (SELECT * FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id
          ORDER BY a.attempt_number DESC LIMIT 100) a
) history ON true
)
SELECT EXISTS (SELECT 1 FROM authorized), d.record, d.created_at, d.id
FROM (SELECT 1) AS singleton LEFT JOIN detail d ON true;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[]) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)
RETURNS TABLE(total bigint, results jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
WITH authorized AS MATERIALIZED (
    SELECT p.id
    FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE session_user = 'hookstride_prod_go_api' AND k.digest = $1 AND octet_length($1) = 32
      AND $13::boolean IS NOT NULL AND $11::bigint BETWEEN 1 AND CASE WHEN $13::boolean THEN 2000 ELSE 200 END
      AND $12::bigint BETWEEN 0 AND 1000000
      AND (NOT $13::boolean OR $12::bigint = 0)
      AND $2 IN ('','pending','delivering','delivered','failed')
      AND length($3)<=160 AND length($6)<=120 AND length($15)<=255
      AND ($4='' OR $4 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
      AND $5 IN ('','api','replay','incoming')
      AND ($7='' OR $7 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
      AND ($14='' OR $14 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
      AND ($8=0 OR $8 BETWEEN 100 AND 599)
      AND ($9 IS NULL OR isfinite($9)) AND ($10 IS NULL OR isfinite($10))
      AND ($9 IS NULL OR $10 IS NULL OR $9<$10)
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
    SELECT e.id,e.project_id,e.source_id, e.destination_id, e.replayed_from, e.event_type, e.idempotency_key, e.status, e.created_at
    FROM authorized p
    JOIN hookstride_data.events e ON e.project_id = p.id
    WHERE ($2::text = '' OR e.status = $2)
      AND ($3::text = '' OR e.event_type = $3)
      AND ($4::text = '' OR e.destination_id = CASE WHEN $4 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $4::uuid END)
      AND ($5::text = '' OR $5 = CASE WHEN e.source_id IS NOT NULL THEN 'incoming' WHEN e.replayed_from IS NOT NULL THEN 'replay' ELSE 'api' END)
      AND ($14::text = '' OR e.source_id = CASE WHEN $14 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $14::uuid END)
      AND ($15::text = '' OR e.idempotency_key = $15)
      AND (
          ($6::text = '' AND $7::text = '')
          OR e.idempotency_key = $6
          OR ($7::text <> '' AND (
              e.id = CASE WHEN $7 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $7::uuid END
              OR e.destination_id = CASE WHEN $7 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $7::uuid END
              OR e.source_id = CASE WHEN $7 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $7::uuid END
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
            'last_error', CASE WHEN last_attempt.failure_type IS NULL OR last_attempt.failure_type='' THEN '' WHEN last_attempt.failure_type IN ('destination_concurrency','circuit_open','auto_replay_unavailable','auto_replay_policy_changed','auto_replay_expired','destination_config_unavailable','invalid_payload_contract','proxy_unavailable','proxy_tunnel_unconfirmed','network_policy','receiver_http','transport_or_unknown') THEN last_attempt.failure_type ELSE 'unknown' END,
            'next_attempt_at', CASE WHEN e.status = 'pending' AND o.available_at > e.created_at THEN o.available_at END,
            'created_at', e.created_at,
            'delivered_at', CASE WHEN last_attempt.outcome = 'delivered' THEN last_attempt.finished_at END
        )
        ORDER BY e.created_at DESC, e.id DESC
    ) AS items
    FROM page e
    LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
        AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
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

$$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text) FROM PUBLIC;
-- Invoker-only, metadata proof. A successful connection or target-pin read
-- is not sufficient. A privilege regression makes the actual API unready.
CREATE FUNCTION hookstride_data.api_contract_ready_inventory(include_timing boolean)
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
WITH required(signature) AS (VALUES
    ('hookstride_data.api_event_details(bytea,uuid[])'),
    ('hookstride_data.api_event_list(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)'),
    ('hookstride_data.api_event_stats(bytea)'),
    ('hookstride_data.api_admission_project(bytea,text)'),
    ('hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean)'),
    ('hookstride_data.api_take_admission(bytea,text,uuid)'),
    ('hookstride_data.api_inbound_source(uuid)'),
    ('hookstride_data.api_accept_inbound(uuid,uuid,bytea,jsonb)'),
    ('hookstride_data.api_take_source_admission(uuid,uuid,uuid,bytea)'),
    ('hookstride_data.api_delivery_preview(bytea,uuid)'),
    ('hookstride_data.api_destination_health(bytea,uuid,integer)'),
    ('hookstride_data.api_recovery_notices(bytea,bigint,integer)'),
    ('hookstride_data.api_delivery_metrics(bytea,integer)')
), selected(signature) AS (
    SELECT signature FROM required
    UNION ALL SELECT 'hookstride_data.api_event_details_v2(bytea,uuid[])' WHERE include_timing IS TRUE
    UNION ALL SELECT 'hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)' WHERE include_timing IS TRUE
), functions AS (SELECT to_regprocedure(signature)::oid AS oid FROM selected)
SELECT include_timing IS NOT NULL AND session_user='hookstride_prod_go_api' AND current_user=session_user
    AND NOT has_schema_privilege('hookstride_data','CREATE')
    AND NOT has_schema_privilege('public','CREATE')
    AND NOT EXISTS (
        SELECT FROM functions f LEFT JOIN pg_proc p ON p.oid=f.oid
        WHERE p.oid IS NULL OR NOT p.prosecdef
          OR p.proowner<>(SELECT relowner FROM pg_class WHERE oid=to_regclass('hookstride_data.projects'))
          OR NOT coalesce(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
          OR NOT has_function_privilege(p.oid,'EXECUTE')
          OR EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
             WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
    )
    AND NOT EXISTS (
        SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.prosecdef
          AND has_function_privilege(p.oid,'EXECUTE')
          AND NOT EXISTS(SELECT FROM functions f WHERE f.oid=p.oid)
    )
    AND NOT EXISTS (
        SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname IN ('hookstride_data','public') AND c.relkind IN ('r','p','v','m','f')
          AND (has_table_privilege(c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            OR has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
            OR (c.oid<>to_regclass('hookstride_data.workspace_escrow_authority')
                AND has_any_column_privilege(c.oid,'SELECT')))
    )
    AND has_column_privilege('hookstride_data.workspace_escrow_authority','id','SELECT')
    AND has_column_privilege('hookstride_data.workspace_escrow_authority','singleton','SELECT');
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_contract_ready_inventory(boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_contract_ready_inventory(boolean) TO hookstride_prod_go_api;

-- Old binary remains ready against either COMPLETE inventory, never partial.
CREATE OR REPLACE FUNCTION hookstride_data.api_contract_ready()
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 SELECT hookstride_data.api_contract_ready_inventory(false)
     OR hookstride_data.api_contract_ready_inventory(true);
$$;
-- New timing-aware binary must require the complete timing inventory.
CREATE FUNCTION hookstride_data.api_contract_ready_v2()
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 SELECT hookstride_data.api_contract_ready_inventory(true);
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_contract_ready(), hookstride_data.api_contract_ready_v2() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_contract_ready(), hookstride_data.api_contract_ready_v2() TO hookstride_prod_go_api;
