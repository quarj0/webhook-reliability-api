-- Dormant dashboard read-only contract. Not embedded/installed/granted by bootstrap.
-- Existing API/worker/publisher readiness and privileges remain unchanged.
CREATE FUNCTION hookstride_data.dashboard_read_scope_v3(bytea,uuid)
RETURNS SETOF uuid LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 SELECT p.id FROM hookstride_data.dashboard_read_keys k
 JOIN hookstride_data.projects p ON p.id=k.project_id
 WHERE session_user='hookstride_prod_go_api'
   AND octet_length($1)=32 AND k.digest=$1 AND p.id=$2
   AND p.active AND p.environment='production'
   AND isfinite(p.config_expires_at) AND p.config_expires_at>statement_timestamp()
   AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=$1)=1
$$;
REVOKE ALL ON FUNCTION hookstride_data.dashboard_read_scope_v3(bytea,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint)
RETURNS TABLE(total bigint,results jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
WITH RECURSIVE authorized AS MATERIALIZED (
 SELECT id FROM hookstride_data.dashboard_read_scope_v3($1,$2) id
 WHERE $3 BETWEEN 1 AND 100 AND $4 BETWEEN 0 AND 1000000
), resolved(project_id,destination_id,id) AS (
 SELECT e.project_id,e.destination_id,e.replayed_from
 FROM authorized p JOIN hookstride_data.events e ON e.project_id=p.id
 WHERE e.status='delivered' AND e.replayed_from IS NOT NULL
 UNION
 SELECT e.project_id,e.destination_id,e.replayed_from
 FROM resolved r JOIN hookstride_data.events e
 ON (e.project_id,e.destination_id,e.id)=(r.project_id,r.destination_id,r.id)
 WHERE e.replayed_from IS NOT NULL
), matching AS NOT MATERIALIZED (
 SELECT e.id,e.project_id,e.destination_id,e.source_id,e.replayed_from,e.event_type,
        e.idempotency_key,e.created_at
 FROM authorized p JOIN hookstride_data.events e ON e.project_id=p.id
 JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
 WHERE d.transport='http' AND e.status='failed'
 AND NOT EXISTS(SELECT FROM resolved r
     WHERE (r.project_id,r.destination_id,r.id)=(e.project_id,e.destination_id,e.id))
), page AS (
 SELECT * FROM matching ORDER BY created_at DESC,id DESC LIMIT CASE WHEN $3 BETWEEN 1 AND 100 THEN $3 ELSE 0 END
 OFFSET CASE WHEN $4 BETWEEN 0 AND 1000000 THEN $4 ELSE 0 END
), result AS (
 SELECT jsonb_agg(jsonb_build_object(
  'id',e.id,'endpoint',e.destination_id,'source_id',e.source_id,'replayed_from',e.replayed_from,
  'event_type',e.event_type,'idempotency_key',e.idempotency_key,'status','failed',
  'transport','http','attempt_count',coalesce(a.attempt_number,0),
  'last_http_status',CASE WHEN a.http_status BETWEEN 100 AND 599 THEN a.http_status END,
  'last_receiver_response_ms',a.receiver_response_us/1000.0,
  'last_error',CASE WHEN a.failure_type IS NULL OR a.failure_type='' THEN ''
    WHEN a.failure_type IN ('destination_concurrency','circuit_open','auto_replay_unavailable',
      'auto_replay_policy_changed','auto_replay_expired','destination_config_unavailable',
      'invalid_payload_contract','proxy_unavailable','proxy_tunnel_unconfirmed','network_policy',
      'receiver_http','transport_or_unknown') THEN a.failure_type ELSE 'unknown' END,
  'next_attempt_at',NULL,'created_at',e.created_at,'delivered_at',NULL
 ) ORDER BY e.created_at DESC,e.id DESC) AS items
 FROM page e LEFT JOIN LATERAL (
  SELECT attempt_number,http_status,receiver_response_us,failure_type
  FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id
  ORDER BY attempt_number DESC LIMIT 1
 ) a ON true
)
SELECT (SELECT count(*) FROM matching),coalesce(result.items,'[]'::jsonb)
FROM authorized CROSS JOIN result
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint) FROM PUBLIC;

-- Team analytics requires the actual finite current source purchase and exact
-- same-database target grant. Custom remains uncommissioned in this release.
CREATE FUNCTION hookstride_data.dashboard_analytics_authority_v3(bytea,uuid)
RETURNS TABLE(project_id uuid,retention_days integer,authority jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 SELECT p.id,p.log_retention_days,jsonb_build_array(
    sub.id,se.epoch,a.id,a.epoch,a.target_id,p.delivery_authority_handoff_epoch,
    sub.current_period_end,a.expires_at,g.expires_at
 )
 FROM hookstride_data.dashboard_read_scope_v3($1,$2) allowed(id)
 JOIN hookstride_data.projects p ON p.id=allowed.id
 JOIN public.webhooks_project dp ON dp.id=p.id AND dp.is_active AND dp.environment='production'
 JOIN public.webhooks_account acc ON acc.id=dp.account_id AND acc.is_active
 JOIN hookstride_data.workspace_intake_projects wp ON wp.project_id=p.id AND wp.workspace_id=acc.id
 JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id=wp.workspace_id
   AND g.allocation_id=p.delivery_authority_allocation_id
   AND g.allocation_epoch=p.delivery_authority_grant_epoch
 JOIN hookstride_data.workspace_intake_grant_projects gp
   ON gp.allocation_id=g.allocation_id AND gp.project_id=p.id
 JOIN public.billing_workspacegoallocation a ON a.id=g.allocation_id AND a.workspace_id=acc.id
   AND a.epoch=g.allocation_epoch AND a.month=g.month AND a.units=g.allocated
   AND a.expires_at=g.expires_at
 JOIN hookstride_data.workspace_escrow_authority target ON target.singleton AND target.id=a.target_id
 JOIN public.controlplane_projectsubscription sub ON sub.id=a.subscription_id
 JOIN public.webhooks_project payer ON payer.id=sub.project_id AND payer.account_id=acc.id
   AND payer.environment='production'
 JOIN public.controlplane_projectsubscriptionsecurityepoch se ON se.subscription_id=sub.id
 WHERE p.log_retention_days BETWEEN 1 AND 366
   AND p.delivery_authority_epoch=1 AND p.delivery_authority_handoff_epoch=dp.django_admission_epoch
   AND p.delivery_authority_handoff_epoch<>'00000000-0000-0000-0000-000000000000'::uuid
   AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
   AND p.delivery_publisher_login=to_regrole('hookstride_prod_go_publisher')::oid
   AND (SELECT count(*) FROM pg_roles r
     WHERE r.oid IN (p.delivery_authority_login,p.delivery_publisher_login)
       AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
           OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
       AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>statement_timestamp())
       AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))=2
   AND a.source='team' AND a.project_ids @> jsonb_build_array(p.id::text)
   AND a.consumed IS NULL AND a.refund_seal_requested_at IS NULL
   AND isfinite(a.expires_at) AND a.expires_at>statement_timestamp()
   AND g.sealed_at IS NULL AND isfinite(g.expires_at) AND g.expires_at>statement_timestamp()
   AND g.month=date_trunc('month',statement_timestamp() AT TIME ZONE 'UTC')::date
   AND sub.plan_code='team' AND sub.status='active' AND sub.provider IN ('direct','manual')
   AND isfinite(sub.current_period_end) AND sub.current_period_end>statement_timestamp()
   AND se.epoch<>'00000000-0000-0000-0000-000000000000'::uuid
$$;
REVOKE ALL ON FUNCTION hookstride_data.dashboard_analytics_authority_v3(bytea,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer)
RETURNS TABLE(project text,window_start timestamptz,window_end timestamptz,
 total bigint,delivered bigint,failed bigint,pending bigint,recovered bigint,
 attempts bigint,succeeded bigint,with_response bigint,with_due_wait bigint,
 with_duration bigint,mean_duration double precision,mean_internal double precision,
 mean_response double precision,mean_due_wait double precision,end_to_end_p95 double precision,
 queue_pending bigint,due_pending bigint,delivering bigint,expired_leases bigint,
 oldest_pending timestamptz,oldest_due timestamptz,oldest_expired timestamptz,
 retrying bigint,actionable_failed bigint,buckets jsonb,authority jsonb,entitlement_retention_days integer)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
WITH RECURSIVE bounds AS (
    SELECT allowed.id, statement_timestamp() AS window_end,
           statement_timestamp() - make_interval(hours => $3::int * 24) AS window_start,
           CASE WHEN $3::int = 1 THEN interval '1 hour' ELSE interval '1 day' END AS step,
           paid.authority,coalesce(paid.retention_days,0) AS entitlement_retention_days
    FROM hookstride_data.dashboard_read_scope_v3($1,$2) allowed(id)
    LEFT JOIN LATERAL hookstride_data.dashboard_analytics_authority_v3($1,$2) paid ON $3=30
    WHERE $3 IN (1,7,30) AND ($3<>30 OR (paid.project_id=allowed.id AND paid.retention_days>=30))
), cohort AS (
    SELECT e.id, e.status, e.created_at,
           date_bin(b.step, e.created_at AT TIME ZONE 'UTC', timestamp '2000-01-01') AS bucket
    FROM bounds b
    JOIN hookstride_data.events e ON e.project_id = b.id
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
        AND d.transport='http'
    WHERE e.created_at BETWEEN b.window_start AND b.window_end
), bucket_counts AS (
    SELECT bucket, count(*) AS total,
           count(*) FILTER (WHERE status = 'delivered') AS delivered,
           count(*) FILTER (WHERE status = 'failed') AS failed,
           count(*) FILTER (WHERE status IN ('pending', 'delivering')) AS pending
    FROM cohort
    GROUP BY bucket
), events AS (
    SELECT coalesce(sum(total), 0)::bigint AS total,
           coalesce(sum(delivered), 0)::bigint AS delivered,
           coalesce(sum(failed), 0)::bigint AS failed,
           coalesce(sum(pending), 0)::bigint AS pending
    FROM bucket_counts
), trend AS (
    SELECT jsonb_agg(jsonb_build_object(
               'start', to_char(series.bucket, 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
               'total', coalesce(c.total, 0),
               'delivered', coalesce(c.delivered, 0),
               'failed', coalesce(c.failed, 0),
               'pending', coalesce(c.pending, 0)
           ) ORDER BY series.bucket) AS buckets
    FROM bounds b
    CROSS JOIN LATERAL generate_series(
        date_bin(b.step, b.window_start AT TIME ZONE 'UTC', timestamp '2000-01-01'),
        date_bin(b.step, b.window_end AT TIME ZONE 'UTC', timestamp '2000-01-01'),
        b.step
    ) AS series(bucket)
    LEFT JOIN bucket_counts c USING (bucket)
), attempts AS (
    SELECT count(*) AS total,
           count(*) FILTER (WHERE a.outcome = 'delivered') AS succeeded,
           count(*) FILTER (
               WHERE e.status = 'delivered' AND a.outcome = 'delivered' AND a.attempt_number > 1
           ) AS recovered,
           count(a.receiver_response_us) AS with_response,
           count(a.due_wait_ms) AS with_due_wait,
           count(a.dispatch_duration_us) AS with_duration,
           round(avg(a.dispatch_duration_us) / 1000, 2)::double precision AS mean_duration,
           round(avg(a.internal_pre_dispatch_us) / 1000, 2)::double precision AS mean_internal,
           round(avg(a.receiver_response_us) / 1000, 2)::double precision AS mean_response,
           round(avg(a.due_wait_ms), 2)::double precision AS mean_due_wait,
           percentile_disc(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM (a.finished_at-e.created_at))*1000)
               FILTER (WHERE e.status='delivered' AND a.outcome='delivered' AND a.finished_at>=e.created_at)::double precision AS end_to_end_p95
    FROM cohort e
    JOIN hookstride_data.delivery_attempts a ON a.event_id = e.id
), resolved_replays(project_id,destination_id,id) AS (
    -- Each delivered replay proves its ancestors recovered, not its siblings.
    -- UNION deduplicates overlapping chains and terminates even on corrupt cycles.
    SELECT e.project_id, e.destination_id, e.replayed_from
    FROM bounds p
    JOIN hookstride_data.events e ON e.project_id = p.id
    WHERE e.status='delivered' AND e.replayed_from IS NOT NULL
    UNION
    SELECT e.project_id, e.destination_id, e.replayed_from
    FROM resolved_replays r
    JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=(r.project_id,r.destination_id,r.id)
    WHERE e.replayed_from IS NOT NULL
), queue_work AS (
    SELECT e.status, e.created_at, coalesce(o.available_at, e.created_at) AS due_at,
           coalesce(o.available_at, e.created_at) <= b.window_end AS due,
           o.lease_token IS NULL OR o.available_at <= b.window_end AS expired,
           EXISTS(SELECT 1 FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id AND a.outcome='retry') AS retried
    FROM bounds b
    JOIN hookstride_data.events e ON e.project_id = b.id
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
        AND d.transport='http'
    LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
        AND (o.scope_project,o.scope_destination)=(e.project_id,e.destination_id)
    WHERE e.status IN ('pending', 'delivering','failed')
      AND (e.status <> 'failed' OR NOT EXISTS (
          SELECT 1 FROM resolved_replays r
          WHERE (r.project_id,r.destination_id,r.id)=(e.project_id,e.destination_id,e.id)
      ))
), queue AS (
    SELECT count(*) FILTER (WHERE status = 'pending') AS pending,
           count(*) FILTER (WHERE status = 'pending' AND due) AS due_pending,
           count(*) FILTER (WHERE status = 'delivering') AS delivering,
           count(*) FILTER (WHERE status = 'delivering' AND expired) AS expired_leases,
           min(created_at) FILTER (WHERE status = 'pending') AS oldest_pending,
           min(due_at) FILTER (WHERE status = 'pending' AND due) AS oldest_due,
           min(due_at) FILTER (WHERE status = 'delivering' AND expired) AS oldest_expired,
           count(*) FILTER (WHERE status IN ('pending','delivering') AND retried) AS retrying,
           count(*) FILTER (WHERE status='failed') AS failed
    FROM queue_work
)
SELECT b.id::text, b.window_start, b.window_end,
       e.total, e.delivered, e.failed, e.pending, a.recovered,
       a.total, a.succeeded, a.with_response, a.with_due_wait, a.with_duration, a.mean_duration,
       a.mean_internal, a.mean_response, a.mean_due_wait, a.end_to_end_p95,
       q.pending, q.due_pending, q.delivering, q.expired_leases,
       q.oldest_pending, q.oldest_due, q.oldest_expired, q.retrying, q.failed, t.buckets,
       b.authority,b.entitlement_retention_days
FROM bounds b CROSS JOIN events e CROSS JOIN attempts a CROSS JOIN queue q CROSS JOIN trend t
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_advanced_analytics_v3(bytea,uuid,text)
RETURNS TABLE(snapshot jsonb,invalid_state boolean,authority jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$

WITH scope AS MATERIALIZED (
 SELECT a.project_id,a.retention_days,a.authority,statement_timestamp() AS end_at
 FROM hookstride_data.dashboard_analytics_authority_v3($1,$2) a
), window_size AS (
 SELECT CASE WHEN $3='1h' THEN 3600 WHEN $3='24h' THEN 86400 WHEN $3='7d' THEN 604800
    WHEN $3 ~ '^([89]|[1-9][0-9]|[1-2][0-9][0-9]|3[0-5][0-9]|360)d$'
        THEN left($3,length($3)-1)::int*86400 END AS seconds,
   CASE WHEN $3='1h' THEN 600 WHEN $3='24h' THEN 14400 WHEN $3='7d' THEN 86400
    WHEN $3 ~ '^([89]|[1-9][0-9]|[1-2][0-9][0-9]|3[0-5][0-9]|360)d$'
        THEN left($3,length($3)-1)::int*14400 END AS step_seconds
), bounds AS MATERIALIZED (
 SELECT *, $3::text AS window, end_at-make_interval(secs=>w.seconds) AS requested_start,
 greatest(end_at-make_interval(secs=>w.seconds),end_at-make_interval(secs=>retention_days*86400)) AS current_start,
 CASE WHEN make_interval(secs=>w.seconds*2)<=make_interval(secs=>retention_days*86400)
      THEN end_at-make_interval(secs=>w.seconds*2) END AS previous_start,
 make_interval(secs=>w.step_seconds) AS step FROM scope CROSS JOIN window_size w WHERE w.seconds IS NOT NULL
), candidate_events AS MATERIALIZED (
 SELECT e.id,e.destination_id,s.id AS source_id,e.status,e.created_at,NULL::timestamptz AS delivered_at
 FROM bounds b JOIN hookstride_data.events e ON e.project_id=b.project_id
 JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id) AND d.transport='http'
 LEFT JOIN hookstride_data.inbound_source_configs s ON (s.project_id,s.id)=(e.project_id,e.source_id)
 WHERE e.created_at>=coalesce(b.previous_start,b.current_start) AND e.created_at<b.end_at

 ORDER BY e.created_at DESC,e.id DESC LIMIT 550001
), candidate_attempts AS MATERIALIZED (
 SELECT a.event_id,a.attempt_number,a.finished_at,a.http_status,a.outcome='delivered' AS successful,
 a.dispatch_duration_us/1000.0 AS dispatch_ms,a.receiver_response_us/1000.0 AS receiver_ms,
 CASE WHEN a.outcome='delivered' THEN NULL
      WHEN a.http_status BETWEEN 300 AND 399 THEN 'http_3xx'
      WHEN a.http_status BETWEEN 400 AND 499 THEN 'http_4xx'
      WHEN a.http_status BETWEEN 500 AND 599 THEN 'http_5xx'
      WHEN a.failure_type IN ('destination_concurrency','circuit_open','network_policy','proxy_unavailable','proxy_tunnel_unconfirmed','destination_config_unavailable','invalid_payload_contract') THEN a.failure_type
      ELSE 'transport_or_unknown' END AS failure_kind
 FROM candidate_events e JOIN hookstride_data.delivery_attempts a ON a.event_id=e.id
 CROSS JOIN bounds b WHERE a.finished_at>=e.created_at AND a.finished_at<b.end_at
 AND (SELECT count(*) FROM candidate_events)<=550000 LIMIT 2000001
)
-- Shared aggregate-only SQL tail. Both callers supply bounds, candidate_events,
-- candidate_attempts with the same scalar columns; no customer payload is read.
, capacity AS MATERIALIZED (
    SELECT (SELECT count(*) FROM candidate_events)>550000
        OR (SELECT count(*) FROM candidate_attempts)>2000000 AS exceeded,
        (EXISTS(SELECT 1 FROM candidate_events WHERE status NOT IN ('pending','delivering','delivered','failed'))
         OR EXISTS(SELECT 1 FROM candidate_attempts WHERE dispatch_ms<0 OR receiver_ms<0)) AS invalid_state
), cohort AS MATERIALIZED (
    SELECT e.*, CASE WHEN e.created_at>=b.current_start THEN 'current' ELSE 'previous' END AS period
    FROM candidate_events e CROSS JOIN bounds b CROSS JOIN capacity c
    WHERE NOT c.exceeded AND NOT c.invalid_state
), attempts AS MATERIALIZED (
    SELECT a.* FROM candidate_attempts a CROSS JOIN capacity c WHERE NOT c.exceeded AND NOT c.invalid_state
), successes AS (
    SELECT event_id,max(finished_at) FILTER (WHERE successful) AS delivered_at,
        bool_or(successful AND attempt_number>1) AS recovered
    FROM attempts GROUP BY event_id
), event_dimensions AS MATERIALIZED (
    SELECT d.period,d.destination_id,d.source_id,d.status,s.recovered,
        elapsed.e2e_ms,width_bucket(elapsed.e2e_ms,ARRAY[0,10,25,50,100,250,500,1000,5000,30000]::numeric[]) AS e2e_bucket
    FROM cohort d LEFT JOIN successes s ON s.event_id=d.id
    CROSS JOIN LATERAL (SELECT CASE WHEN d.status='delivered' AND coalesce(d.delivered_at,s.delivered_at)>=d.created_at
        THEN extract(epoch FROM (coalesce(d.delivered_at,s.delivered_at)-d.created_at))*1000 END AS e2e_ms) elapsed
), event_groups AS (
    SELECT d.period,
        CASE WHEN grouping(d.destination_id)=0 THEN 'destination'
             WHEN grouping(d.source_id)=0 THEN 'source' ELSE 'period' END AS dimension,
        CASE WHEN grouping(d.destination_id)=0 THEN d.destination_id::text
             WHEN grouping(d.source_id)=0 THEN d.source_id::text ELSE '' END AS resource,
        count(*) AS accepted,
        count(*) FILTER (WHERE d.status='delivered') AS delivered,
        count(*) FILTER (WHERE d.status='failed') AS failed,
        count(*) FILTER (WHERE d.status IN ('pending','delivering')) AS pending,
        count(*) FILTER (WHERE d.status='delivered' AND d.recovered) AS recovered,
        count(*) FILTER (WHERE d.source_id IS NULL) AS unattributed,
        count(e2e_ms) AS e2e_samples,
        percentile_disc(ARRAY[0.50,0.95,0.99]) WITHIN GROUP (ORDER BY e2e_ms)
          FILTER (WHERE e2e_ms IS NOT NULL) AS e2e_p,
        ARRAY[
          count(*) FILTER (WHERE e2e_bucket=1),
          count(*) FILTER (WHERE e2e_bucket=2),
          count(*) FILTER (WHERE e2e_bucket=3),
          count(*) FILTER (WHERE e2e_bucket=4),
          count(*) FILTER (WHERE e2e_bucket=5),
          count(*) FILTER (WHERE e2e_bucket=6),
          count(*) FILTER (WHERE e2e_bucket=7),
          count(*) FILTER (WHERE e2e_bucket=8),
          count(*) FILTER (WHERE e2e_bucket=9),
          count(*) FILTER (WHERE e2e_bucket=10)
        ] AS e2e_hist
    FROM event_dimensions d
    GROUP BY GROUPING SETS ((d.period),(d.period,d.destination_id),(d.period,d.source_id))
    HAVING grouping(d.destination_id,d.source_id)=3 OR
        (d.period='current' AND (grouping(d.destination_id)=0 OR d.source_id IS NOT NULL))
), attempt_dimensions AS MATERIALIZED (
    SELECT e.period,e.destination_id,e.source_id,a.attempt_number,a.http_status,
        a.dispatch_ms,a.receiver_ms,a.failure_kind,
        width_bucket(a.dispatch_ms::numeric,ARRAY[0,10,25,50,100,250,500,1000,5000,30000]::numeric[]) AS dispatch_bucket,
        width_bucket(a.receiver_ms::numeric,ARRAY[0,10,25,50,100,250,500,1000,5000,30000]::numeric[]) AS receiver_bucket
    FROM cohort e JOIN attempts a ON a.event_id=e.id
), attempt_groups AS (
    SELECT period,
        CASE WHEN grouping(destination_id)=0 THEN 'destination'
             WHEN grouping(source_id)=0 THEN 'source' ELSE 'period' END AS dimension,
        CASE WHEN grouping(destination_id)=0 THEN destination_id::text
             WHEN grouping(source_id)=0 THEN source_id::text ELSE '' END AS resource,
        count(*) AS total,
        count(*) FILTER (WHERE attempt_number>1) AS retried,
        count(*) FILTER (WHERE http_status BETWEEN 100 AND 599) AS with_http_status,
        count(dispatch_ms) AS dispatch_samples,
        percentile_disc(ARRAY[.50,.95,.99]) WITHIN GROUP (ORDER BY dispatch_ms) FILTER (WHERE dispatch_ms IS NOT NULL) AS dispatch_p,
        count(receiver_ms) AS receiver_samples,
        percentile_disc(ARRAY[.50,.95,.99]) WITHIN GROUP (ORDER BY receiver_ms) FILTER (WHERE receiver_ms IS NOT NULL) AS receiver_p,
        ARRAY[
          count(*) FILTER (WHERE dispatch_bucket=1),
          count(*) FILTER (WHERE dispatch_bucket=2),
          count(*) FILTER (WHERE dispatch_bucket=3),
          count(*) FILTER (WHERE dispatch_bucket=4),
          count(*) FILTER (WHERE dispatch_bucket=5),
          count(*) FILTER (WHERE dispatch_bucket=6),
          count(*) FILTER (WHERE dispatch_bucket=7),
          count(*) FILTER (WHERE dispatch_bucket=8),
          count(*) FILTER (WHERE dispatch_bucket=9),
          count(*) FILTER (WHERE dispatch_bucket=10)
        ] AS dispatch_hist,
        ARRAY[
          count(*) FILTER (WHERE receiver_bucket=1),
          count(*) FILTER (WHERE receiver_bucket=2),
          count(*) FILTER (WHERE receiver_bucket=3),
          count(*) FILTER (WHERE receiver_bucket=4),
          count(*) FILTER (WHERE receiver_bucket=5),
          count(*) FILTER (WHERE receiver_bucket=6),
          count(*) FILTER (WHERE receiver_bucket=7),
          count(*) FILTER (WHERE receiver_bucket=8),
          count(*) FILTER (WHERE receiver_bucket=9),
          count(*) FILTER (WHERE receiver_bucket=10)
        ] AS receiver_hist
    FROM attempt_dimensions
    GROUP BY GROUPING SETS ((period),(period,destination_id),(period,source_id))
    HAVING grouping(destination_id,source_id)=3 OR
        (period='current' AND (grouping(destination_id)=0 OR source_id IS NOT NULL))
), http_counts AS (
    SELECT period,
        CASE WHEN grouping(destination_id)=0 THEN 'destination'
             WHEN grouping(source_id)=0 THEN 'source' ELSE 'period' END AS dimension,
        CASE WHEN grouping(destination_id)=0 THEN destination_id::text
             WHEN grouping(source_id)=0 THEN source_id::text ELSE '' END AS resource,
        http_status,count(*) AS n FROM attempt_dimensions
    WHERE http_status BETWEEN 100 AND 599
    GROUP BY GROUPING SETS ((period,http_status),(period,destination_id,http_status),(period,source_id,http_status))
    HAVING grouping(destination_id,source_id)=3 OR
        (period='current' AND (grouping(destination_id)=0 OR source_id IS NOT NULL))
), http_groups AS (
    SELECT period,dimension,resource,jsonb_agg(jsonb_build_object('status',http_status,'count',n) ORDER BY http_status) AS items
    FROM http_counts GROUP BY period,dimension,resource
), failure_counts AS (
    SELECT period,
        CASE WHEN grouping(destination_id)=0 THEN 'destination'
             WHEN grouping(source_id)=0 THEN 'source' ELSE 'period' END AS dimension,
        CASE WHEN grouping(destination_id)=0 THEN destination_id::text
             WHEN grouping(source_id)=0 THEN source_id::text ELSE '' END AS resource,
        failure_kind,count(*) AS n FROM attempt_dimensions
    WHERE failure_kind IS NOT NULL
    GROUP BY GROUPING SETS ((period,failure_kind),(period,destination_id,failure_kind),(period,source_id,failure_kind))
    HAVING grouping(destination_id,source_id)=3 OR
        (period='current' AND (grouping(destination_id)=0 OR source_id IS NOT NULL))
), failure_groups AS (
    SELECT period,dimension,resource,jsonb_agg(jsonb_build_object('kind',failure_kind,'count',n) ORDER BY failure_kind) AS items
    FROM failure_counts GROUP BY period,dimension,resource
), groups AS (
    SELECT period,dimension,resource FROM event_groups
    UNION SELECT 'current','period',''
    UNION SELECT 'previous','period','' FROM bounds WHERE previous_start IS NOT NULL
), ranked_groups AS MATERIALIZED (
    SELECT g.*,row_number() OVER (PARTITION BY g.dimension ORDER BY coalesce(e.accepted,0) DESC,g.resource) AS rank
    FROM groups g LEFT JOIN event_groups e USING(period,dimension,resource)
), histogram_bounds AS (
    SELECT lower_ms,upper_ms,ordinality::integer AS bin
    FROM unnest(ARRAY[0,10,25,50,100,250,500,1000,5000,30000],ARRAY[10,25,50,100,250,500,1000,5000,30000,NULL]::integer[])
        WITH ORDINALITY AS ranges(lower_ms,upper_ms,ordinality)
), summaries AS MATERIALIZED (
    SELECT g.period,g.dimension,g.resource,g.rank,coalesce(e.accepted,0) AS accepted,
        coalesce(e.unattributed,0) AS unattributed,
        jsonb_build_object(
          'events',jsonb_build_object('accepted',coalesce(e.accepted,0),'delivered',coalesce(e.delivered,0),
             'failed',coalesce(e.failed,0),'pending',coalesce(e.pending,0),'recovered_after_retry',coalesce(e.recovered,0)),
          'attempts',jsonb_build_object('total',coalesce(a.total,0),'retried',coalesce(a.retried,0),
             'with_http_status',coalesce(a.with_http_status,0)),
          'latency',jsonb_build_object(
            'end_to_end_ms',jsonb_build_object('samples',coalesce(e.e2e_samples,0),'p50',e.e2e_p[1],'p95',e.e2e_p[2],'p99',e.e2e_p[3],
              'histogram',(SELECT jsonb_agg(jsonb_build_object('lower_ms',lower_ms,'upper_ms',upper_ms,
                  'count',coalesce(e.e2e_hist[bin],0)) ORDER BY bin) FROM histogram_bounds)),
            'dispatch_ms',jsonb_build_object('samples',coalesce(a.dispatch_samples,0),'p50',a.dispatch_p[1],'p95',a.dispatch_p[2],'p99',a.dispatch_p[3],
              'histogram',(SELECT jsonb_agg(jsonb_build_object('lower_ms',lower_ms,'upper_ms',upper_ms,
                  'count',coalesce(a.dispatch_hist[bin],0)) ORDER BY bin) FROM histogram_bounds)),
            'receiver_ms',jsonb_build_object('samples',coalesce(a.receiver_samples,0),'p50',a.receiver_p[1],'p95',a.receiver_p[2],'p99',a.receiver_p[3],
              'histogram',(SELECT jsonb_agg(jsonb_build_object('lower_ms',lower_ms,'upper_ms',upper_ms,
                  'count',coalesce(a.receiver_hist[bin],0)) ORDER BY bin) FROM histogram_bounds))),
          'http_status',coalesce(h.items,'[]'::jsonb),'failures',coalesce(f.items,'[]'::jsonb)) AS metrics
    FROM ranked_groups g
    LEFT JOIN event_groups e USING(period,dimension,resource)
    LEFT JOIN attempt_groups a USING(period,dimension,resource)
    LEFT JOIN http_groups h USING(period,dimension,resource)
    LEFT JOIN failure_groups f USING(period,dimension,resource)
    WHERE g.dimension='period' OR g.rank<=100
), ranked AS (
    SELECT * FROM summaries WHERE dimension<>'period'
), retry_counts AS (
    SELECT date_bin(b.step,a.finished_at,b.current_start) AS bucket,
        count(*) AS attempts,count(*) FILTER (WHERE a.attempt_number>1) AS retries
    FROM bounds b JOIN cohort e ON e.period='current' JOIN attempts a ON a.event_id=e.id
    WHERE a.finished_at>=b.current_start AND a.finished_at<b.end_at GROUP BY bucket
), retry_trend AS (
    SELECT jsonb_agg(jsonb_build_object('start',series.bucket,'attempts',coalesce(r.attempts,0),
        'retries',coalesce(r.retries,0)) ORDER BY series.bucket) AS items
    FROM bounds b CROSS JOIN LATERAL generate_series(b.current_start,b.end_at-interval '1 microsecond',b.step) AS series(bucket)
    LEFT JOIN retry_counts r USING(bucket)
)
SELECT CASE WHEN c.invalid_state OR c.exceeded THEN NULL ELSE jsonb_build_object(
    'project',b.project_id::text,'environment','production','window',b.window,
    'captured_at',b.end_at,
    'current',(SELECT metrics||jsonb_build_object('start',b.current_start,'end',b.end_at)
        FROM summaries WHERE period='current' AND dimension='period'),
    'previous',CASE WHEN b.previous_start IS NOT NULL THEN
        (SELECT metrics||jsonb_build_object('start',b.previous_start,'end',b.requested_start)
            FROM summaries WHERE period='previous' AND dimension='period') END,
    'destinations',coalesce((SELECT jsonb_agg(metrics||jsonb_build_object('id',resource) ORDER BY rank)
        FROM ranked WHERE dimension='destination' AND rank<=100),'[]'::jsonb),
    'sources',coalesce((SELECT jsonb_agg(metrics||jsonb_build_object('id',resource) ORDER BY rank)
        FROM ranked WHERE dimension='source' AND rank<=100),'[]'::jsonb),
    'retry_trend',t.items,
    'coverage',jsonb_build_object('retention_days',b.retention_days,
        'current_complete_by_retention',b.current_start=b.requested_start,
        'previous_complete_by_retention',b.previous_start IS NOT NULL,
        'requested_start',b.requested_start,
        'source_unattributed_events',(SELECT unattributed FROM summaries WHERE period='current' AND dimension='period'),
        'destination_groups',(SELECT count(*) FROM ranked_groups WHERE dimension='destination'),
        'source_groups',(SELECT count(*) FROM ranked_groups WHERE dimension='source'),
        'resource_limit',100)
    ) END AS snapshot,c.invalid_state,b.authority
FROM bounds b CROSS JOIN capacity c CROSS JOIN retry_trend t
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_advanced_analytics_v3(bytea,uuid,text) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT CASE WHEN $3=0 AND $4 IS NULL THEN EXISTS (
  SELECT FROM hookstride_data.dashboard_read_scope_v3($1,$2) allowed(id)
  JOIN hookstride_data.projects p ON p.id=allowed.id
  WHERE p.log_retention_days BETWEEN 1 AND 366)
 WHEN $3 BETWEEN 1 AND 366 AND $4 IS NOT NULL THEN EXISTS (
  SELECT FROM hookstride_data.dashboard_analytics_authority_v3($1,$2) a
  WHERE a.retention_days=$3 AND a.authority=$4)
 ELSE false END
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb) FROM PUBLIC;

-- Read-only committed allowance; never a source reservation or debit writer.
CREATE FUNCTION hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)
RETURNS TABLE(project text,workspace text,allocation text,target text,handoff text,
 epoch bigint,allocated bigint,consumed bigint,month text,expires_at timestamptz,
 observed_at timestamptz,ids text[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
WITH scope AS MATERIALIZED (
 SELECT p.id project, b.workspace_id workspace, g.allocation_id allocation,
        g.allocation_epoch epoch, g.allocated, g.consumed, g.month, g.expires_at,
        p.delivery_authority_handoff_epoch handoff, a.id target,
        source.project_ids source_ids
 FROM hookstride_data.dashboard_read_scope_v3($1,$2) allowed(id)
 JOIN hookstride_data.projects p ON p.id=allowed.id
 JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 JOIN hookstride_data.workspace_intake_grants g ON
   (g.workspace_id,g.allocation_id,g.allocation_epoch)=(b.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
 JOIN hookstride_data.workspace_intake_grant_projects gp ON
   (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
 JOIN public.webhooks_project dp ON dp.id=p.id AND dp.account_id=b.workspace_id
   AND dp.is_active AND dp.environment='production'
 JOIN public.webhooks_account account ON account.id=dp.account_id AND account.is_active
 JOIN public.billing_workspacegoallocation source ON source.id=g.allocation_id
   AND source.workspace_id=b.workspace_id AND source.epoch=g.allocation_epoch
   AND source.month=g.month AND source.units=g.allocated AND source.expires_at=g.expires_at
 CROSS JOIN hookstride_data.workspace_escrow_authority a
 WHERE p.id=$2 AND b.workspace_id=$3
  AND source.target_id=a.id AND source.source IN ('free','flex','team')
  AND source.consumed IS NULL AND source.refund_seal_requested_at IS NULL
  AND isfinite(source.expires_at) AND source.expires_at>statement_timestamp()
  AND p.delivery_authority_handoff_epoch=dp.django_admission_epoch
  AND p.delivery_authority_epoch=1
  AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
  AND p.delivery_publisher_login=to_regrole('hookstride_prod_go_publisher')::oid
  AND (SELECT count(*) FROM pg_roles r
     WHERE r.oid IN (p.delivery_authority_login,p.delivery_publisher_login)
       AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
           OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
       AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>statement_timestamp())
       AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))=2
  AND g.allocation_id=$4::uuid AND g.allocation_epoch=$5
  AND a.singleton AND a.id=$6::uuid AND p.delivery_authority_handoff_epoch=$7::uuid
  AND p.active AND p.environment='production' AND p.delivery_authority_epoch>0
  AND isfinite(p.config_expires_at) AND p.config_expires_at>statement_timestamp()
  AND g.month=date_trunc('month',statement_timestamp() AT TIME ZONE 'UTC')::date
  AND g.sealed_at IS NULL AND isfinite(g.expires_at) AND g.expires_at>statement_timestamp()
  AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=$1)=1
), members AS MATERIALIZED (
 SELECT gp.project_id::text project_id, coalesce(u.accepted,0) accepted,
        (p.environment='production' AND b.workspace_id=s.workspace) AS bound
 FROM scope s JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.allocation_id=s.allocation
 JOIN hookstride_data.projects p ON p.id=gp.project_id
 LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
 LEFT JOIN hookstride_data.monthly_usage u ON (u.project_id,u.month)=(gp.project_id,s.month)
 ORDER BY gp.project_id LIMIT 201
), totals AS (
 SELECT array_agg(project_id ORDER BY project_id) ids,
        coalesce(sum(accepted),0) consumed, count(*) n,
        bool_and(coalesce(bound,false)) bound FROM members
)
SELECT s.project::text,s.workspace::text,s.allocation::text,s.target::text,s.handoff::text,
       s.epoch,s.allocated,s.consumed,s.month::text,s.expires_at,statement_timestamp(),t.ids
FROM scope s CROSS JOIN totals t
WHERE t.n BETWEEN 1 AND 200 AND t.bound AND t.consumed=s.consumed
 AND CASE WHEN jsonb_typeof(s.source_ids)='array' THEN
      jsonb_array_length(s.source_ids)=t.n AND s.source_ids @> to_jsonb(t.ids)
      AND to_jsonb(t.ids) @> s.source_ids ELSE false END
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)
RETURNS TABLE(project text,environment text,runtime_verification text,observed_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT receipt.* FROM hookstride_data.dashboard_read_scope_v3($1,$2) p(id)
 CROSS JOIN LATERAL hookstride_data.api_delivery_security_posture($1,p.id,$3) receipt
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid) FROM PUBLIC;
