-- Explicit reviewed private setup only. Does not change the existing queue-page
-- contract, authorize a new login or install automatically on application startup.
BEGIN;
CREATE SCHEMA hookstride_ops AUTHORIZATION CURRENT_USER;
REVOKE ALL ON SCHEMA hookstride_ops FROM PUBLIC;
CREATE FUNCTION hookstride_ops.ops_fleet_aggregate_v2(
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
             AND rolcanlogin AND (rolvaliduntil IS NULL OR rolvaliduntil>observed_at)
             AND NOT (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole
                                      OR rolreplication OR rolinherit)
             AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
             AND NOT EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles member
                 ON member.oid=m.member WHERE m.roleid=pg_roles.oid AND NOT member.rolsuper)
       )
       OR has_database_privilege(session_user,current_database(),
           'CREATE,CONNECT WITH GRANT OPTION,TEMPORARY WITH GRANT OPTION')
       OR NOT has_schema_privilege(session_user, 'hookstride_ops', 'USAGE')
       OR has_schema_privilege(session_user, 'hookstride_data', 'USAGE')
       OR has_schema_privilege(session_user, 'hookstride_ops', 'CREATE')
       OR has_schema_privilege(session_user, 'hookstride_ops', 'USAGE WITH GRANT OPTION')
       OR NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname='hookstride_ops'
           AND n.nspowner=current_user::regrole::oid)
       OR EXISTS(SELECT FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) a
           WHERE n.nspname='hookstride_ops' AND a.grantee<>n.nspowner
             AND (a.grantee<>session_user::regrole::oid OR a.privilege_type<>'USAGE'
                  OR a.is_grantable OR a.grantor<>n.nspowner))
       OR EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname='hookstride_ops')
       OR EXISTS(SELECT FROM pg_proc f JOIN pg_namespace n ON n.oid=f.pronamespace
           WHERE n.nspname='hookstride_ops'
             AND f.oid<>'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure)
       OR EXISTS(SELECT FROM pg_proc f CROSS JOIN LATERAL aclexplode(f.proacl) a
           WHERE f.oid='hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure
             AND a.grantee<>f.proowner
             AND (a.grantee<>session_user::regrole::oid OR a.privilege_type<>'EXECUTE'
                  OR a.is_grantable OR a.grantor<>f.proowner))
       OR EXISTS (SELECT FROM pg_namespace n WHERE n.nspname <> 'information_schema'
           AND left(n.nspname,3) <> 'pg_'
           AND has_schema_privilege(session_user,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
       OR EXISTS (SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname <> 'information_schema' AND left(n.nspname,3) <> 'pg_'
           AND CASE WHEN c.relkind='S' THEN
               has_sequence_privilege(session_user,c.oid,'USAGE,SELECT,UPDATE')
               ELSE false END)
       OR EXISTS (
           SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname <> 'information_schema' AND left(n.nspname,3) <> 'pg_'
             AND CASE WHEN c.relkind IN ('r','p','v','m','f') THEN (
               has_table_privilege(session_user,c.oid,
                                   'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(session_user,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
             ) ELSE false END
       )
       OR EXISTS (
           SELECT FROM pg_proc f JOIN pg_namespace n ON n.oid=f.pronamespace
           WHERE n.nspname <> 'information_schema' AND left(n.nspname,3) <> 'pg_'
             AND f.oid <> 'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure::oid
             AND (
                 (has_schema_privilege(session_user,n.oid,'USAGE')
                  AND (n.nspname IN ('hookstride_data','hookstride_ops') OR f.prosecdef)
                  AND has_function_privilege(session_user,f.oid,'EXECUTE'))
                 OR EXISTS(SELECT FROM aclexplode(f.proacl) a
                           WHERE a.grantee=session_user::regrole::oid)
             )
       )
       OR has_function_privilege(session_user,
           'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])','EXECUTE WITH GRANT OPTION')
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
        JOIN hookstride_data.workspace_intake_grants g ON g.workspace_id=b.workspace_id
          AND g.allocation_id=p.delivery_authority_allocation_id
          AND g.allocation_epoch=p.delivery_authority_grant_epoch
        JOIN hookstride_data.workspace_intake_grant_projects gp
          ON gp.allocation_id=g.allocation_id AND gp.project_id=p.id
        WHERE p.environment='production' AND p.active
          AND p.config_expires_at>observed_at AND p.delivery_authority_epoch>0
          AND p.delivery_authority_login=to_regrole('hookstride_prod_go_worker')::oid
          AND p.delivery_publisher_login=to_regrole('hookstride_prod_go_publisher')::oid
          AND p.delivery_authority_handoff_epoch IS NOT NULL
          AND p.delivery_authority_handoff_epoch<>'00000000-0000-0000-0000-000000000000'::uuid
          AND g.sealed_at IS NULL AND g.expires_at>observed_at
          AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=p.delivery_authority_login
            AND r.rolcanlogin AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>observed_at)
            AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
              OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
            AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))
          AND EXISTS(SELECT FROM pg_roles r WHERE r.oid=p.delivery_publisher_login
            AND r.rolcanlogin AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>observed_at)
            AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
              OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
            AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))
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
REVOKE ALL ON FUNCTION hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[]) FROM PUBLIC;
COMMIT;
