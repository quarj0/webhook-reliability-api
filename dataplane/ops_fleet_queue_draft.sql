-- Explicit private setup, not installed by normal application startup.
-- Depends on the commissioned delivery and workspace budget schema.
BEGIN;

CREATE FUNCTION hookstride_data.ops_fleet_queue_page_v1(
    expected_target uuid, after_project uuid
) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    observed_at timestamptz := statement_timestamp();
    result jsonb;
BEGIN
    IF session_user <> 'hookstride_ops_fleet_reader'
       OR NOT EXISTS (
           SELECT FROM pg_roles
           WHERE rolname = session_user
             AND NOT (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolreplication)
             AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
       )
       OR has_schema_privilege(session_user, 'hookstride_data', 'CREATE')
       OR EXISTS (
           SELECT FROM pg_class c
           WHERE c.relnamespace = 'hookstride_data'::regnamespace
             AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
             AND (
               has_table_privilege(session_user, c.oid,
                                   'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(session_user, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
             )
       )
       OR NOT EXISTS (
           SELECT FROM hookstride_data.workspace_escrow_authority
           WHERE singleton AND id = expected_target
       ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Ops fleet queue scope unavailable';
    END IF;

    WITH candidates AS MATERIALIZED (
        SELECT p.id
        FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id = p.id
        WHERE p.environment = 'production' AND p.active
          AND p.config_expires_at > observed_at
          AND p.delivery_authority_epoch > 0
          AND p.delivery_authority_login IS NOT NULL AND p.delivery_publisher_login IS NOT NULL
          AND (after_project IS NULL OR p.id > after_project)
        ORDER BY p.id
        LIMIT 21
    ), page AS (
        SELECT id FROM candidates ORDER BY id LIMIT 20
    ), gauges AS (
        SELECT p.id, q.*
        FROM page p CROSS JOIN LATERAL (
            SELECT count(*) AS sampled,
                   count(*) FILTER (WHERE status = 'pending' AND available_at <= observed_at) AS due,
                   count(*) FILTER (WHERE status = 'pending' AND available_at > observed_at)
                       AS scheduled,
                   count(*) FILTER (WHERE status = 'delivering') AS delivering,
                   count(*) FILTER (WHERE status = 'delivering'
                       AND (lease_token IS NULL OR available_at <= observed_at)) AS expired,
                   min(available_at) FILTER (WHERE status = 'pending' AND available_at <= observed_at)
                       AS oldest
            FROM (
                SELECT e.status, o.available_at, o.lease_token
                FROM hookstride_data.delivery_outbox o
                JOIN hookstride_data.events e ON e.id = o.event_id
                    AND e.project_id = o.scope_project AND e.destination_id = o.scope_destination
                WHERE o.scope_project = p.id AND e.status IN ('pending', 'delivering')
                ORDER BY o.available_at, o.event_id LIMIT 1001
            ) work
        ) q
    )
    SELECT jsonb_build_object(
        'contractVersion', 1,
        'asOf', observed_at,
        'next', CASE WHEN (SELECT count(*) FROM candidates) > 20
                     THEN (SELECT id FROM page ORDER BY id DESC LIMIT 1) END,
        'projects', COALESCE(jsonb_agg(jsonb_build_object(
            'projectId', g.id,
            'queueLowerBound', CASE WHEN g.sampled > 1000 THEN 1001 END,
            'queue', CASE WHEN g.sampled <= 1000 THEN jsonb_build_object(
                'due', g.due,
                'scheduled', g.scheduled,
                'delivering', g.delivering,
                'expired', g.expired,
                'oldest_due_seconds', floor(extract(epoch FROM (observed_at - g.oldest)))::bigint
            ) END
        ) ORDER BY g.id), '[]'::jsonb)
    ) INTO result
    FROM gauges g;
    RETURN result;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.ops_fleet_queue_page_v1(uuid, uuid) FROM PUBLIC;
COMMIT;
