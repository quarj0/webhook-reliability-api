-- Review candidate only. No bootstrap, role or execution grant changes.
-- Requires the scoped V3 contract and reviewed revision counters.
CREATE TABLE hookstride_data.source_publication_receipts (
 project_id uuid NOT NULL REFERENCES hookstride_data.projects(id) ON DELETE CASCADE,
 source_id uuid NOT NULL, generation bigint NOT NULL, handoff uuid NOT NULL,
 revision timestamptz NOT NULL, paused boolean NOT NULL,
 PRIMARY KEY(project_id,source_id)
);
REVOKE ALL ON hookstride_data.source_publication_receipts FROM PUBLIC;

CREATE FUNCTION hookstride_data.api_observation_v3(
 key_digest bytea, target uuid, kind text, filters text[], recovery boolean
) RETURNS TABLE(body jsonb, days integer, receipt jsonb)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog SET timezone='UTC' AS $$
DECLARE
 observed timestamptz := statement_timestamp();
 retained integer;
 span integer;
 bins integer;
 step interval;
 first_at timestamptz;
BEGIN
 SELECT p.log_retention_days INTO retained
 FROM hookstride_data.dashboard_read_scope_v3(key_digest,target) allowed(id)
 JOIN hookstride_data.projects p ON p.id=allowed.id;
 IF retained IS NULL OR retained NOT BETWEEN 1 AND 366 OR recovery IS NULL THEN RETURN; END IF;
 days := 0;
 IF recovery THEN
   IF kind IS DISTINCT FROM 'destinations/observability' THEN RETURN; END IF;
   SELECT a.retention_days,a.authority INTO days,receipt
   FROM hookstride_data.dashboard_analytics_authority_v3(key_digest,target) a;
   IF receipt IS NULL OR days IS DISTINCT FROM retained THEN RETURN; END IF;
 END IF;
 IF kind='source-state' AND cardinality(filters)=1 THEN
   SELECT jsonb_build_object('project',target,'source',r.source_id,'revision',r.revision,
     'published',NOT r.paused,'paused',r.paused,
     'has_history',EXISTS(SELECT FROM hookstride_data.inbound_receipts i
        WHERE i.project_id=target AND i.source_id=r.source_id)
       OR EXISTS(SELECT FROM hookstride_data.events e
        WHERE e.project_id=target AND e.source_id=r.source_id))
   INTO body
   FROM hookstride_data.source_publication_receipts r
   JOIN hookstride_data.projects p ON p.id=r.project_id
     AND p.config_generation=r.generation AND p.delivery_authority_handoff_epoch=r.handoff
   WHERE r.project_id=target AND r.source_id=filters[1]::uuid
     AND ((r.paused AND NOT EXISTS(SELECT FROM hookstride_data.inbound_source_configs c
          WHERE c.id=r.source_id AND c.project_id=target))
       OR (NOT r.paused AND EXISTS(SELECT FROM hookstride_data.api_inbound_source(r.source_id) a
          WHERE a.project=target::text)));
   IF NOT FOUND THEN RETURN; END IF;
 ELSIF kind='delivery-history-revision' AND filters IS NULL THEN
   SELECT jsonb_build_object('project',target,'revision',
     encode(sha256(convert_to(target::text||':'||coalesce(sum(r.revision),0)::text,'UTF8')),'hex'))
   INTO body FROM hookstride_data.delivery_history_revisions r WHERE r.project_id=target;
 ELSIF kind='delivery-throughput' AND cardinality(filters)=1 THEN
   IF filters[1]='1h' THEN span:=3600;
   ELSIF filters[1]='24h' THEN span:=86400;
   ELSIF filters[1] ~ '^[1-9][0-9]{0,2}d$' THEN
     span:=rtrim(filters[1],'d')::integer;
     IF span NOT BETWEEN 7 AND least(retained,360) THEN RETURN; END IF;
     span:=span*86400;
   ELSE RETURN; END IF;
   bins:=CASE WHEN span=604800 THEN 7 ELSE 6 END;
   step:=make_interval(secs=>span/bins);
   first_at:=observed-make_interval(secs=>span);
   WITH counts AS (
     SELECT date_bin(step,e.created_at,first_at) AS bucket,
       count(*) FILTER(WHERE e.status='delivered') AS delivered,
       count(*) FILTER(WHERE e.status='failed') AS failed,
       count(*) FILTER(WHERE e.status IN ('pending','delivering') AND EXISTS(
         SELECT FROM hookstride_data.delivery_attempts a WHERE a.event_id=e.id AND a.outcome='retry')) AS retried
     FROM hookstride_data.events e JOIN hookstride_data.destinations d
       ON d.project_id=e.project_id AND d.id=e.destination_id AND d.active AND d.transport='http'
     WHERE e.project_id=target AND e.created_at>=first_at AND e.created_at<observed
     GROUP BY 1
   )
   SELECT jsonb_build_object('project',target,'window',filters[1],'start',first_at,'end',observed,
      'buckets',jsonb_agg(jsonb_build_object('start',b.bucket,'delivered',coalesce(c.delivered,0),
       'failed',coalesce(c.failed,0),'retried',coalesce(c.retried,0)) ORDER BY b.bucket))
   INTO body FROM generate_series(first_at,observed-step,step) b(bucket) LEFT JOIN counts c USING(bucket);
 ELSIF kind='destinations/observability' AND cardinality(filters) BETWEEN 1 AND 50 THEN
   SELECT jsonb_build_object('project',target,'observed_at',observed,
     'results',coalesce(jsonb_agg(jsonb_build_object(
       'destination',d.id,'total',m.total,'delivered',m.delivered,'failed',m.failed,
       'mean_receiver_response_ms',m.response,'queued_count',least(q.n,10000),
       'queued_count_capped',q.n>10000,'oldest_queued_age_seconds',
        CASE WHEN q.n BETWEEN 1 AND 10000 THEN greatest(0,extract(epoch FROM observed-q.oldest)) END,
       'dispatch_concurrency',l.concurrency,'circuit_state',CASE
         WHEN c.failures IS NULL THEN 'not_observed' WHEN c.probe_until>observed THEN 'probe_in_progress'
         WHEN c.open_until>observed THEN 'open' WHEN c.open_until IS NOT NULL THEN 'half_open_ready'
         WHEN c.failures>0 THEN 'degraded' ELSE 'closed' END) ORDER BY d.id),'[]'::jsonb))
   INTO body FROM hookstride_data.destinations d
   CROSS JOIN LATERAL (
     SELECT count(*) total,count(*) FILTER(WHERE e.status='delivered') delivered,
       count(*) FILTER(WHERE e.status='failed') failed,
       round(sum(a.us)/nullif(sum(a.samples),0)/1000,2) response
     FROM hookstride_data.events e CROSS JOIN LATERAL (
       SELECT sum(t.receiver_response_us)::numeric us,count(t.receiver_response_us) samples
       FROM hookstride_data.delivery_attempts t WHERE t.event_id=e.id
     ) a
     WHERE e.project_id=target AND e.destination_id=d.id
       AND e.created_at>=observed-interval '24 hours' AND e.created_at<observed
       AND e.status NOT IN ('held_for_credits','expired_for_credits')
   ) m
   LEFT JOIN hookstride_data.destination_circuits c ON recovery AND c.project_id=target AND c.destination_id=d.id
   LEFT JOIN hookstride_data.destination_dispatch_limits l ON recovery AND l.project_id=target AND l.destination_id=d.id
   CROSS JOIN LATERAL (
     SELECT count(*) n,min(e.created_at) oldest
     FROM (SELECT event_id FROM hookstride_data.delivery_outbox o
       WHERE recovery AND o.scope_project=target AND o.scope_destination=d.id
       ORDER BY o.available_at,o.event_id LIMIT 10001) sample
     JOIN hookstride_data.events e ON e.id=sample.event_id AND e.project_id=target AND e.destination_id=d.id
   ) q
   WHERE d.project_id=target AND d.transport='http' AND d.id=ANY(filters::uuid[]);
 ELSE RETURN; END IF;
 RETURN NEXT;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_observation_v3(bytea,uuid,text,text[],boolean) FROM PUBLIC;
