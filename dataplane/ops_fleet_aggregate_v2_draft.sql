-- Explicit reviewed private setup only. Does not change the existing queue-page
-- contract, authorize a new login or install automatically on application startup.
BEGIN;
CREATE FUNCTION hookstride_data.ops_fleet_aggregate_v2(
    expected_target uuid, selected_days integer, excluded_workspaces uuid[]
) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    observed_at timestamptz := statement_timestamp();
    window_start timestamptz;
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
             AND c.relkind IN ('r','p','v','m','f')
             AND (
               has_table_privilege(session_user,c.oid,
                                   'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(session_user,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
             )
       )
       OR EXISTS (
           SELECT FROM pg_proc f
           WHERE f.pronamespace='hookstride_data'::regnamespace AND f.prosecdef
             AND f.oid NOT IN (
                 'hookstride_data.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure::oid,
                 COALESCE(to_regprocedure('hookstride_data.ops_fleet_queue_page_v1(uuid,uuid)')::oid,0)
             )
             AND has_function_privilege(session_user,f.oid,'EXECUTE')
       )
       OR NOT EXISTS (
           SELECT FROM hookstride_data.workspace_escrow_authority
           WHERE singleton AND id = expected_target
       ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Ops fleet aggregate scope unavailable';
    END IF;
    IF selected_days IS NULL OR selected_days NOT IN (1,7,30)
       OR excluded_workspaces IS NULL OR cardinality(excluded_workspaces)>1000
       OR array_position(excluded_workspaces,NULL) IS NOT NULL THEN
        RAISE invalid_parameter_value USING MESSAGE = 'Invalid aggregate window';
    END IF;
    window_start := (
        (observed_at AT TIME ZONE 'UTC')::date - (selected_days - 1)
    )::timestamp AT TIME ZONE 'UTC';

    WITH projects AS MATERIALIZED (
        SELECT p.id, b.workspace_id
        FROM hookstride_data.projects p
        JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
        WHERE p.environment='production' AND p.active
          AND p.config_expires_at>observed_at AND p.delivery_authority_epoch>0
          AND p.delivery_authority_login IS NOT NULL
          AND p.delivery_publisher_login IS NOT NULL
          AND p.delivery_authority_login<>p.delivery_publisher_login
          AND p.delivery_authority_handoff_epoch IS NOT NULL
    ), history AS MATERIALIZED (
        SELECT e.status
        FROM projects p JOIN hookstride_data.events e ON e.project_id=p.id
        WHERE NOT(p.workspace_id=ANY(excluded_workspaces))
          AND e.created_at BETWEEN window_start AND observed_at
        LIMIT 100001
    ), totals AS (
        SELECT count(*) AS sampled,
               count(*) FILTER(WHERE status='pending') AS pending,
               count(*) FILTER(WHERE status='delivering') AS delivering,
               count(*) FILTER(WHERE status='delivered') AS delivered,
               count(*) FILTER(WHERE status='failed') AS failed,
               count(*) FILTER(WHERE status='held_for_credits') AS held,
               count(*) FILTER(WHERE status='expired_for_credits') AS expired
        FROM history
    ), work AS MATERIALIZED (
        SELECT e.status,o.available_at,o.lease_token
        FROM projects p JOIN hookstride_data.delivery_outbox o ON o.scope_project=p.id
        JOIN hookstride_data.events e ON e.id=o.event_id
           AND e.project_id=o.scope_project AND e.destination_id=o.scope_destination
        WHERE e.status IN ('pending','delivering')
        LIMIT 100001
    ), queue AS (
        SELECT count(*) AS sampled,
               count(*) FILTER(WHERE status='pending' AND available_at<=observed_at) AS due,
               count(*) FILTER(WHERE status='pending' AND available_at>observed_at) AS scheduled,
               count(*) FILTER(WHERE status='delivering') AS delivering,
               count(*) FILTER(WHERE status='delivering'
                 AND (lease_token IS NULL OR available_at<=observed_at)) AS expired,
               min(available_at) FILTER(WHERE status='pending' AND available_at<=observed_at) AS oldest
        FROM work
    )
    SELECT jsonb_build_object(
        'contractVersion',2,'target',expected_target,'start',window_start,'asOf',observed_at,
        'days', selected_days,
        'coverage','active_commissioned_production_projects',
        'projects',(SELECT count(*) FROM projects),
        'activeProductionOutsideCoverage',(
            SELECT count(*) FROM hookstride_data.projects p
            WHERE p.environment='production' AND p.active
              AND NOT EXISTS (SELECT FROM projects covered WHERE covered.id=p.id)
        ),
        'historyLowerBound',CASE WHEN t.sampled>100000 THEN 100001 END,
        'history',CASE WHEN t.sampled<=100000 THEN jsonb_build_object(
            'accepted',t.sampled,'pending',t.pending,'delivering',t.delivering,
            'delivered',t.delivered,'failed',t.failed,'held_for_credits',t.held,
            'expired_for_credits',t.expired,
            'other',t.sampled-t.pending-t.delivering-t.delivered-t.failed-t.held-t.expired
        ) END,
        'queueLowerBound',CASE WHEN q.sampled>100000 THEN 100001 END,
        'queue',CASE WHEN q.sampled<=100000 THEN jsonb_build_object(
            'due',q.due,'scheduled',q.scheduled,'delivering',q.delivering,
            'expired',q.expired,
            'oldest_due_seconds',floor(extract(epoch FROM(observed_at-q.oldest)))::bigint
        ) END
    ) INTO result FROM totals t CROSS JOIN queue q;
    RETURN result;
END;
$$;
REVOKE ALL ON FUNCTION hookstride_data.ops_fleet_aggregate_v2(uuid,integer,uuid[]) FROM PUBLIC;
COMMIT;
