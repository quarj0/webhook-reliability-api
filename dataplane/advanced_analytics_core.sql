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
    ) END AS snapshot,c.invalid_state
FROM bounds b CROSS JOIN capacity c CROSS JOIN retry_trend t;
