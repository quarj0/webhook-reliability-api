-- REVIEW-ONLY future v2 restricted history contract. Never source this file
-- from the existing bootstrap, schema initializer or a live database.
-- The exact legacy signatures/readiness/ACL remain untouched. The isolated
-- rehearsal grants only these three wrappers temporarily, then rolls back.
CREATE FUNCTION hookstride_data.event_history_v2_scope_allowed(grants text[], needed text)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN needed IS NULL OR needed NOT IN ('events:read','events:export','metrics:read') THEN false
        WHEN grants IS NULL THEN needed <> 'events:export'
        WHEN array_ndims(grants) IS DISTINCT FROM 1 THEN false
        ELSE COALESCE(
            cardinality(grants) BETWEEN 1 AND 18 AND array_position(grants,NULL::text) IS NULL
            AND grants <@ ARRAY[
                'events:write','events:read','events:replay','destinations:read','destinations:write',
                'sources:read','sources:write','routes:read','routes:write','metrics:read',
                'alerts:read','alerts:write','usage:read','secrets:rotate','transforms:write',
                'events:bulk-replay','events:export','destinations:test'
            ]::text[]
            AND cardinality(grants)=(SELECT count(DISTINCT g) FROM unnest(grants) AS g)
            AND needed=ANY(grants),false)
        END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.event_history_v2_scope_allowed(text[],text)
    FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

-- Authorization derives project from the credential, not supplied project IDs.
-- Runs under wrapper schema owner, uses authenticated login rather than SET ROLE.
CREATE FUNCTION hookstride_data.event_history_v2_authorized(digest bytea, needed text, dashboard_only boolean)
RETURNS TABLE(id uuid) LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT p.id FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id=k.project_id
    WHERE session_user='hookstride_prod_go_api'
      AND current_user=(SELECT pg_get_userbyid(relowner) FROM pg_class
          WHERE oid=to_regclass('hookstride_data.projects'))
      AND EXISTS (SELECT FROM pg_roles r WHERE r.rolname=session_user AND r.rolcanlogin
          AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
          AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))
      AND k.digest=$1 AND octet_length($1)=32 AND $3 IS NOT NULL
      AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=$1)=1
      AND p.environment='production' AND p.active AND k.revoked_at IS NULL
      AND p.config_expires_at>statement_timestamp()
      AND (k.expires_at IS NULL OR k.expires_at>statement_timestamp())
      AND hookstride_data.event_history_v2_scope_allowed(k.scopes,$2)
      AND (NOT $3 OR EXISTS(SELECT FROM hookstride_data.dashboard_read_keys d
            WHERE d.digest=k.digest AND d.project_id=p.id))
      AND ($2<>'events:export' OR (NOT $3 AND k.scopes IS NOT NULL AND EXISTS(
            SELECT FROM hookstride_data.api_keys a WHERE a.digest=k.digest AND a.project_id=p.id)));
$$;
REVOKE ALL ON FUNCTION hookstride_data.event_history_v2_authorized(bytea,text,boolean)
    FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

-- Repeat strict read-time evidence allowlist; never disclose raw credentials.
CREATE FUNCTION hookstride_data.event_history_v2_headers(raw jsonb, request_side boolean, event_id uuid, destination_id uuid)
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(jsonb_object_agg(k,
        CASE WHEN k IN ('Authorization','X-Api-Key','X-Webhook-Signature','Webhook-Signature')
          THEN to_jsonb('[REDACTED]'::text) ELSE v END),'{}'::jsonb)
    FROM jsonb_each(CASE WHEN jsonb_typeof($1)='object' THEN $1 ELSE '{}'::jsonb END) AS e(k,v)
    WHERE jsonb_typeof(v)='string'
      AND CASE WHEN $2 THEN
        (k='Content-Type' AND v=to_jsonb('application/json'::text))
        OR (k='User-Agent' AND v=to_jsonb('Hookstride-Go-Prototype'::text))
        OR (k IN ('X-Webhook-Id','Webhook-Id') AND v=to_jsonb($3::text))
        OR (k='X-Webhook-Destination' AND v=to_jsonb($4::text))
        OR (k IN ('X-Webhook-Timestamp','Webhook-Timestamp') AND (v#>>'{}') ~ '^[0-9]{1,16}$')
        OR k IN ('Authorization','X-Api-Key','X-Webhook-Signature','Webhook-Signature')
      ELSE
        (k='Content-Type' AND (v#>>'{}') IN ('application/json','application/problem+json',
            'text/plain','text/html','application/octet-stream'))
        OR (k='Content-Length' AND (v#>>'{}') ~ '^[0-9]{1,19}$')
        OR (k='Retry-After' AND (v#>>'{}') ~ '^[0-9]{1,10}$'
            AND (CASE WHEN (v#>>'{}') ~ '^[0-9]{1,10}$' THEN (v#>>'{}')::bigint END)<=2147483647)
      END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.event_history_v2_headers(jsonb,boolean,uuid,uuid)
    FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

CREATE FUNCTION hookstride_data.event_history_v2_failure(value text)
RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN $1 IS NULL OR $1='' THEN '' WHEN $1 IN (
        'destination_concurrency','circuit_open','auto_replay_unavailable','auto_replay_policy_changed',
        'auto_replay_expired','destination_config_unavailable','invalid_payload_contract',
        'proxy_unavailable','proxy_tunnel_unconfirmed','network_policy','receiver_http','transport_or_unknown'
    ) THEN $1 ELSE 'unknown' END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.event_history_v2_failure(text)
    FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

CREATE FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[],boolean)
RETURNS TABLE(authorized boolean,record jsonb,created_at timestamptz,event_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $function$
WITH authorized AS MATERIALIZED (
    SELECT id FROM hookstride_data.event_history_v2_authorized($1,
       CASE WHEN $3 THEN 'events:export' ELSE 'events:read' END,false)
    WHERE $3 IS NOT NULL AND cardinality($2) BETWEEN 1 AND 200
      AND CASE WHEN array_ndims($2)=1 THEN array_position($2,NULL::uuid) IS NULL ELSE false END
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
    'status', CASE WHEN e.status='held_for_credits' AND (e.credit_hold_expires_at IS NULL OR e.credit_hold_expires_at<=statement_timestamp()) THEN 'expired_for_credits' ELSE e.status END,
    'credit_hold_expires_at', e.credit_hold_expires_at,
    'transport', d.transport,
    'polling', polling.progress,
    'replayed_from', e.replayed_from,
    'auto_replayed_at', e.recovery_replayed_at,
    'idempotency_key', e.idempotency_key,
    'payload', CASE WHEN e.status='expired_for_credits' OR (e.status='held_for_credits' AND (e.credit_hold_expires_at IS NULL OR e.credit_hold_expires_at<=statement_timestamp())) THEN 'null'::jsonb ELSE e.payload END,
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
    AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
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
                   'request_headers', hookstride_data.event_history_v2_headers(a.request_header_evidence,true,e.id,e.destination_id),
                   'response_headers', hookstride_data.event_history_v2_headers(a.response_header_evidence,false,e.id,e.destination_id),
                   'internal_pre_dispatch_ms', a.internal_pre_dispatch_us / 1000.0,
                   'due_wait_ms', a.due_wait_ms,
                   'receiver_response_ms', a.receiver_response_us / 1000.0,
                   'response_body', '',
                   'error', hookstride_data.event_history_v2_failure(a.failure_type),
                   'created_at', a.finished_at
               ) ORDER BY a.attempt_number DESC
           ) AS attempts
    FROM (SELECT * FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id ORDER BY a.attempt_number DESC LIMIT 100) a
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

SELECT EXISTS(SELECT 1 FROM authorized), d.record,d.created_at,d.id
FROM (SELECT 1) singleton LEFT JOIN detail d ON true;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_details_v2(bytea,uuid[],boolean) FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

CREATE FUNCTION hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text,boolean,boolean)
RETURNS TABLE(total bigint,results jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $function$
WITH authorized AS MATERIALIZED (
    SELECT id FROM hookstride_data.event_history_v2_authorized($1,
        CASE WHEN $16 THEN 'events:export' ELSE 'events:read' END,$13 OR $17)
    WHERE $13 IS NOT NULL AND $16 IS NOT NULL AND $17 IS NOT NULL
      AND NOT ($16 AND ($13 OR $17)) AND NOT ($13 AND $17)
      AND $11 BETWEEN 1 AND CASE WHEN $13 THEN 2000 ELSE 200 END
      AND $12 BETWEEN 0 AND 1000000 AND (NOT ($13 OR $16) OR $12=0)
      AND $2 IN ('','pending','delivering','delivered','failed','held_for_credits','expired_for_credits')
      AND length($3)<=160 AND length($6)<=120 AND length($15)<=255
      AND ($4='' OR $4 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
      AND $5 IN ('','api','replay','incoming')
      AND ($7='' OR $7 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') AND ($14='' OR $14 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
      AND ($8 IN (0,-2,-5) OR $8 BETWEEN 100 AND 599)
      AND ($9 IS NULL OR isfinite($9)) AND ($10 IS NULL OR isfinite($10))
      AND ($9 IS NULL OR $10 IS NULL OR $9<$10)
), matching AS NOT MATERIALIZED (
    SELECT e.id,e.project_id,e.source_id, e.destination_id, e.replayed_from, e.event_type, e.idempotency_key,
        CASE WHEN e.status='held_for_credits' AND (e.credit_hold_expires_at IS NULL OR e.credit_hold_expires_at<=statement_timestamp()) THEN 'expired_for_credits' ELSE e.status END AS status,
        e.created_at, e.credit_hold_expires_at
    FROM authorized p
    JOIN hookstride_data.events e ON e.project_id = p.id
    WHERE ($2::text = '' OR ($2 NOT IN ('held_for_credits','expired_for_credits') AND e.status=$2)
          OR ($2='held_for_credits' AND e.status=$2 AND e.credit_hold_expires_at>statement_timestamp())
          OR ($2='expired_for_credits' AND (e.status=$2 OR (e.status='held_for_credits' AND (e.credit_hold_expires_at IS NULL OR e.credit_hold_expires_at<=statement_timestamp())))))
      AND ($3::text = '' OR e.event_type = $3)
      AND ($4::text = '' OR e.destination_id = CASE WHEN $4 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $4::uuid END)
      AND ($5::text = '' OR $5 = CASE WHEN e.source_id IS NOT NULL THEN 'incoming' WHEN e.replayed_from IS NOT NULL THEN 'replay' ELSE 'api' END)
      AND ($14::text = '' OR e.source_id = CASE WHEN $14 ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$' THEN $14::uuid END)
      AND ($15::text = '' OR e.idempotency_key = $15)
      AND (
          ($6::text = '' AND $7::text = '')
          OR e.idempotency_key = $6
          OR EXISTS (SELECT 1 FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id
                     AND a.http_status=CASE WHEN $6 ~ '^[1-5][0-9]{2}$' THEN $6::int END)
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
          SELECT 1 FROM hookstride_data.delivery_attempts a WHERE a.event_id = e.id AND (a.http_status = $8
          OR ($8=-2 AND a.http_status BETWEEN 200 AND 299)
          OR ($8=-5 AND a.http_status BETWEEN 500 AND 599))
      ))
      AND ($9::timestamptz IS NULL OR e.created_at >= $9)
      AND ($10::timestamptz IS NULL OR e.created_at < $10)
), page AS (
    SELECT * FROM matching
    ORDER BY created_at DESC, id DESC
    LIMIT least(greatest(coalesce($11,0),0),2000) OFFSET least(greatest(coalesce($12,0),0),1000000)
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
            'last_error', hookstride_data.event_history_v2_failure(last_attempt.failure_type),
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
    AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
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
           SELECT 1 FROM matching LIMIT CASE WHEN $13::boolean OR $16::boolean THEN least(greatest(coalesce($11,0),0),2000) + 1 END
       ) counted), COALESCE(results.items, '[]'::jsonb)
FROM authorized CROSS JOIN results;

$function$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text,boolean,boolean) FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

CREATE FUNCTION hookstride_data.api_event_stats_v2(bytea)
RETURNS TABLE(project text,total bigint,delivered bigint,failed bigint,pending bigint,polling bigint,held_for_credits bigint,expired_for_credits bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $function$
SELECT p.id::text, totals.total, totals.delivered, totals.failed, totals.pending,
    totals.polling, totals.held, totals.expired
FROM hookstride_data.event_history_v2_authorized($1,'metrics:read',false) p
CROSS JOIN LATERAL (
    SELECT count(*) FILTER (WHERE e.status NOT IN ('held_for_credits','expired_for_credits')) AS total,
        count(*) FILTER (WHERE d.transport='http' AND e.status='delivered') AS delivered,
        count(*) FILTER (WHERE d.transport='http' AND e.status='failed') AS failed,
        count(*) FILTER (WHERE d.transport='http' AND e.status IN ('pending','delivering')) AS pending,
        count(*) FILTER (WHERE d.transport='polling' AND e.status NOT IN ('held_for_credits','expired_for_credits')) AS polling,
        count(*) FILTER (WHERE e.status='held_for_credits' AND e.credit_hold_expires_at>statement_timestamp()) AS held,
        count(*) FILTER (WHERE e.status='expired_for_credits' OR (e.status='held_for_credits'
          AND (e.credit_hold_expires_at IS NULL OR e.credit_hold_expires_at<=statement_timestamp()))) AS expired
    FROM hookstride_data.events e JOIN hookstride_data.destinations d
       ON (d.project_id,d.id)=(e.project_id,e.destination_id)
    WHERE e.project_id=p.id
) totals;
$function$;
REVOKE ALL ON FUNCTION hookstride_data.api_event_stats_v2(bytea) FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_legacy,hookstride_prod_go_publisher;

