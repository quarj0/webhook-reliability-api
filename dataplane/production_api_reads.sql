-- Operation-scoped lookup functions are private, invoked by static definer
-- entrypoints below. No arbitrary project or credential table is exposed.
CREATE FUNCTION hookstride_data.api_dashboard_scope(key_digest bytea)
RETURNS SETOF uuid LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT p.id FROM hookstride_data.dashboard_read_keys k
    JOIN hookstride_data.projects p ON p.id=k.project_id
    WHERE k.digest=key_digest AND octet_length(key_digest)=32
      AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=key_digest)=1
      AND p.active AND p.environment='production' AND p.config_expires_at>statement_timestamp();
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_dashboard_scope(bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_metrics_scope(key_digest bytea)
RETURNS SETOF uuid LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT p.id FROM hookstride_data.scoped_history_keys k
    JOIN hookstride_data.projects p ON p.id=k.project_id
    WHERE k.digest=key_digest AND octet_length(key_digest)=32
      AND (SELECT count(*) FROM hookstride_data.scoped_history_keys h WHERE h.digest=key_digest)=1
      AND p.active AND p.environment='production' AND p.config_expires_at>statement_timestamp()
      AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at>statement_timestamp())
      AND hookstride_data.key_scope_allowed(k.scopes,'metrics:read');
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_metrics_scope(bytea) FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_delivery_preview(bytea,uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT EXISTS(SELECT FROM hookstride_data.api_dashboard_scope($1) p WHERE p=$2);
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_delivery_preview(bytea,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_delivery_preview(bytea,uuid) TO hookstride_prod_go_api;

CREATE FUNCTION hookstride_data.api_destination_health(bytea,uuid,integer)
RETURNS TABLE(project text,destination text,active boolean,observed_at timestamptz,
    failures integer,open_until timestamptz,probe_until timestamptz,blocked_until timestamptz,
    concurrency integer,queued integer,earliest timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
WITH authorized AS MATERIALIZED (
		    SELECT id FROM hookstride_data.api_dashboard_scope($1) id
		)
		SELECT p.id::text,d.id::text,d.active,statement_timestamp(),
		       c.failures,c.open_until,c.probe_until,l.blocked_until,l.concurrency,
		       q.n,q.earliest
		FROM authorized p
		LEFT JOIN hookstride_data.destinations d ON d.project_id=p.id AND d.id=$2::uuid
		LEFT JOIN hookstride_data.destination_circuits c ON (c.project_id,c.destination_id)=(d.project_id,d.id)
		LEFT JOIN hookstride_data.destination_dispatch_limits l ON (l.project_id,l.destination_id)=(d.project_id,d.id)
		CROSS JOIN LATERAL (
		    SELECT count(*)::int n,min(available_at) earliest FROM (
		        SELECT available_at FROM hookstride_data.delivery_outbox o
		        WHERE o.scope_project=d.project_id AND o.scope_destination=d.id
		        ORDER BY available_at,event_id LIMIT LEAST(GREATEST($3,1),10001)
		    ) sample
		) q;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_destination_health(bytea,uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_destination_health(bytea,uuid,integer) TO hookstride_prod_go_api;

CREATE FUNCTION hookstride_data.api_recovery_notices(bytea,bigint,integer)
RETURNS TABLE(project text,high_water bigint,sequence bigint,destination text,kind text,observed_at timestamptz,event_id text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
WITH authorized AS MATERIALIZED (
   SELECT id FROM hookstride_data.api_dashboard_scope($1) id WHERE $2>=0
 )
 SELECT p.id::text,COALESCE(s.last_sequence,0),n.sequence,n.destination_id::text,n.kind,n.observed_at,n.event_id::text
 FROM authorized p
 LEFT JOIN hookstride_data.recovery_notice_sequences s ON s.project_id=p.id
 LEFT JOIN LATERAL (
   SELECT sequence,destination_id,kind,observed_at,event_id
   FROM hookstride_data.recovery_notices
   WHERE project_id=p.id AND sequence>$2
   ORDER BY sequence LIMIT LEAST(GREATEST($3,1),100)
 ) n ON true
 ORDER BY n.sequence;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_recovery_notices(bytea,bigint,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_recovery_notices(bytea,bigint,integer) TO hookstride_prod_go_api;

CREATE FUNCTION hookstride_data.api_delivery_metrics(bytea,integer)
RETURNS TABLE(project text,window_start timestamptz,window_end timestamptz,
    total bigint,delivered bigint,failed bigint,pending bigint,recovered bigint,
    attempts bigint,succeeded bigint,with_response bigint,with_due_wait bigint,
    mean_internal double precision,mean_response double precision,mean_due_wait double precision,
    queue_pending bigint,due_pending bigint,delivering bigint,expired_leases bigint,
    oldest_pending timestamptz,oldest_due timestamptz,oldest_expired timestamptz,buckets jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
WITH bounds AS (
    SELECT authorized.id AS id, statement_timestamp() AS window_end,
           statement_timestamp() - make_interval(hours => $2::int * 24) AS window_start,
           CASE WHEN $2::int = 1 THEN interval '1 hour' ELSE interval '1 day' END AS step
    FROM hookstride_data.api_metrics_scope($1) authorized(id) WHERE $2 IN (1,7,30)
), cohort AS (
    SELECT e.id, e.status,
           date_bin(b.step, e.created_at AT TIME ZONE 'UTC', timestamp '2000-01-01') AS bucket
    FROM bounds b
    JOIN hookstride_data.events e ON e.project_id = b.id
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
           round(avg(a.internal_pre_dispatch_us) / 1000, 2)::double precision AS mean_internal,
           round(avg(a.receiver_response_us) / 1000, 2)::double precision AS mean_response,
           round(avg(a.due_wait_ms), 2)::double precision AS mean_due_wait
    FROM cohort e
    JOIN hookstride_data.delivery_attempts a ON a.event_id = e.id
), queue_work AS (
    SELECT e.status, e.created_at, coalesce(o.available_at, e.created_at) AS due_at,
           coalesce(o.available_at, e.created_at) <= b.window_end AS due,
           o.lease_token IS NULL OR o.available_at <= b.window_end AS expired
    FROM bounds b
    JOIN hookstride_data.events e ON e.project_id = b.id
    LEFT JOIN hookstride_data.delivery_outbox o ON o.event_id = e.id
    WHERE e.status IN ('pending', 'delivering')
), queue AS (
    SELECT count(*) FILTER (WHERE status = 'pending') AS pending,
           count(*) FILTER (WHERE status = 'pending' AND due) AS due_pending,
           count(*) FILTER (WHERE status = 'delivering') AS delivering,
           count(*) FILTER (WHERE status = 'delivering' AND expired) AS expired_leases,
           min(created_at) FILTER (WHERE status = 'pending') AS oldest_pending,
           min(due_at) FILTER (WHERE status = 'pending' AND due) AS oldest_due,
           min(due_at) FILTER (WHERE status = 'delivering' AND expired) AS oldest_expired
    FROM queue_work
)
SELECT b.id::text, b.window_start, b.window_end,
       e.total, e.delivered, e.failed, e.pending, a.recovered,
       a.total, a.succeeded, a.with_response, a.with_due_wait,
       a.mean_internal, a.mean_response, a.mean_due_wait,
       q.pending, q.due_pending, q.delivering, q.expired_leases,
       q.oldest_pending, q.oldest_due, q.oldest_expired, t.buckets
FROM bounds b CROSS JOIN events e CROSS JOIN attempts a CROSS JOIN queue q CROSS JOIN trend t;


$$;
REVOKE ALL ON FUNCTION hookstride_data.api_delivery_metrics(bytea,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_delivery_metrics(bytea,integer) TO hookstride_prod_go_api;
