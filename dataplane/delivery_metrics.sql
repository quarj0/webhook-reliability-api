WITH authorized AS (
    SELECT p.id
    FROM hookstride_data.api_keys k
    JOIN hookstride_data.projects p ON p.id = k.project_id
    WHERE k.digest = $1 AND p.active AND k.revoked_at IS NULL
      AND (k.expires_at IS NULL OR k.expires_at > statement_timestamp())
), bounds AS (
    SELECT a.id, statement_timestamp() AS window_end,
           statement_timestamp() - make_interval(hours => $2::int * 24) AS window_start
    FROM authorized a
), cohort AS (
    SELECT e.id, e.status
    FROM bounds b
    JOIN hookstride_data.events e ON e.project_id = b.id
    WHERE e.created_at BETWEEN b.window_start AND b.window_end
), events AS (
    SELECT count(*) AS total,
           count(*) FILTER (WHERE status = 'delivered') AS delivered,
           count(*) FILTER (WHERE status = 'failed') AS failed,
           count(*) FILTER (WHERE status IN ('pending', 'delivering')) AS pending
    FROM cohort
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
       q.oldest_pending, q.oldest_due, q.oldest_expired
FROM bounds b CROSS JOIN events e CROSS JOIN attempts a CROSS JOIN queue q;
