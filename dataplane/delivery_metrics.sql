WITH RECURSIVE bounds AS (
    SELECT $1::uuid AS id, statement_timestamp() AS window_end,
           statement_timestamp() - make_interval(hours => $2::int * 24) AS window_start,
           CASE WHEN $2::int = 1 THEN interval '1 hour' ELSE interval '1 day' END AS step
), cohort AS (
    SELECT e.id, e.status, e.created_at,
           date_bin(b.step, e.created_at AT TIME ZONE 'UTC', timestamp '2000-01-01') AS bucket
    FROM bounds b
    JOIN hookstride_data.events e ON e.project_id = b.id
    JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(e.project_id,e.destination_id)
        AND d.transport='http'
    WHERE e.created_at BETWEEN b.window_start AND b.window_end
      AND e.status NOT IN ('held_for_credits','expired_for_credits')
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
       q.oldest_pending, q.oldest_due, q.oldest_expired, q.retrying, q.failed, t.buckets
FROM bounds b CROSS JOIN events e CROSS JOIN attempts a CROSS JOIN queue q CROSS JOIN trend t;
