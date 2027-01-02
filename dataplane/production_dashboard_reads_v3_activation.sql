-- Separate owner-reviewed EXECUTE-only activation for the complete V3
-- private dashboard profile. This source is never run by schema bootstrap.
-- Existing legacy and complete timing profiles retain exact old readiness.
-- No partial or mixed inventory can claim V3 readiness.
CREATE FUNCTION hookstride_data.api_contract_ready_v3()
RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
WITH required(signature) AS (VALUES
    ('hookstride_data.api_event_details(bytea,uuid[])'),
    ('hookstride_data.api_event_list(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)'),
    ('hookstride_data.api_event_stats(bytea)'),
    ('hookstride_data.api_admission_project(bytea,text)'),
    ('hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean)'),
    ('hookstride_data.api_take_admission(bytea,text,uuid)'),
    ('hookstride_data.api_inbound_source(uuid)'),
    ('hookstride_data.api_accept_inbound(uuid,uuid,bytea,jsonb)'),
    ('hookstride_data.api_take_source_admission(uuid,uuid,uuid,bytea)'),
    ('hookstride_data.api_delivery_preview(bytea,uuid)'),
    ('hookstride_data.api_destination_health(bytea,uuid,integer)'),
    ('hookstride_data.api_recovery_notices(bytea,bigint,integer)'),
    ('hookstride_data.api_delivery_metrics(bytea,integer)'),
    ('hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint)'),
    ('hookstride_data.api_advanced_analytics_v3(bytea,uuid,text)'),
    ('hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer)'),
    ('hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb)'),
    ('hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)'),
    ('hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)')
    UNION ALL SELECT 'hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)'
    WHERE to_regprocedure('hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)') IS NOT NULL
), functions AS (SELECT to_regprocedure(signature)::oid AS oid FROM required)
SELECT session_user='hookstride_prod_go_api' AND current_user=session_user

    AND EXISTS (
        SELECT FROM pg_roles r WHERE r.rolname=session_user AND r.rolcanlogin
          AND NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
          AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>statement_timestamp())
          AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid)
          AND NOT EXISTS(SELECT FROM pg_auth_members m JOIN pg_roles giver ON giver.oid=m.member
              WHERE m.roleid=r.oid AND (m.inherit_option OR m.set_option OR NOT m.admin_option
                  OR NOT (giver.rolsuper OR giver.rolcreaterole)))
          AND NOT EXISTS(SELECT FROM pg_db_role_setting st WHERE st.setrole=r.oid)
          AND NOT pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
          AND NOT pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')
    )
    AND current_setting('session_replication_role')='origin'
    AND NOT EXISTS (
        SELECT FROM pg_namespace n WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
          AND (has_schema_privilege(n.oid,'CREATE,USAGE WITH GRANT OPTION')
            OR (n.nspname NOT IN ('hookstride_data','public') AND has_schema_privilege(n.oid,'USAGE')))
    )
    AND NOT EXISTS (
        SELECT FROM functions f LEFT JOIN pg_proc p ON p.oid=f.oid
        WHERE p.oid IS NULL OR NOT p.prosecdef
          OR p.proowner<>(SELECT relowner FROM pg_class WHERE oid=to_regclass('hookstride_data.projects'))
          OR NOT coalesce(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
          OR NOT has_function_privilege(p.oid,'EXECUTE')
          OR has_function_privilege(p.oid,'EXECUTE WITH GRANT OPTION')
          OR EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
             WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
    )
    AND NOT EXISTS (
        SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.prosecdef
          AND has_function_privilege(p.oid,'EXECUTE')
          AND NOT EXISTS(SELECT FROM functions f WHERE f.oid=p.oid)
    )

    AND NOT EXISTS (
        SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
          AND CASE WHEN c.relkind IN ('r','p','v','m','f') THEN
              (has_table_privilege(c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               OR has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
               OR (c.oid<>to_regclass('hookstride_data.workspace_escrow_authority')
                   AND has_any_column_privilege(c.oid,'SELECT')))
            WHEN c.relkind='S' THEN has_sequence_privilege(c.oid,'USAGE,SELECT,UPDATE')
            ELSE false END
    )
    AND NOT EXISTS (
        SELECT FROM pg_attribute a WHERE a.attrelid=to_regclass('hookstride_data.workspace_escrow_authority')
          AND a.attnum>0 AND NOT a.attisdropped
          AND (a.attname NOT IN ('id','singleton') AND has_column_privilege(a.attrelid,a.attnum,'SELECT')
               OR has_column_privilege(a.attrelid,a.attnum,'SELECT WITH GRANT OPTION'))
    )
    AND NOT EXISTS (
        SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname<>'hookstride_data' AND left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
          AND p.prosecdef AND p.prorettype NOT IN ('trigger'::regtype,'event_trigger'::regtype)
          AND ((has_schema_privilege(n.oid,'USAGE') AND has_function_privilege(p.oid,'EXECUTE'))
            OR EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) acl
                WHERE acl.grantee=session_user::regrole::oid AND acl.privilege_type='EXECUTE'))
    )
    AND NOT EXISTS (
        SELECT FROM pg_roles r CROSS JOIN pg_proc p
        WHERE r.rolname IN ('hookstride_prod_go_worker','hookstride_prod_go_publisher','hookstride_prod_go_legacy')
          AND p.oid IN (
            to_regprocedure('hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)'),
            to_regprocedure('hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint)'),
            to_regprocedure('hookstride_data.api_advanced_analytics_v3(bytea,uuid,text)'),
            to_regprocedure('hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer)'),
            to_regprocedure('hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb)'),
            to_regprocedure('hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)'),
            to_regprocedure('hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)')
          ) AND has_function_privilege(r.oid,p.oid,'EXECUTE')
    )
    AND NOT EXISTS (
        SELECT FROM pg_roles r CROSS JOIN pg_proc p
        WHERE r.rolname IN ('hookstride_prod_go_api','hookstride_prod_go_worker','hookstride_prod_go_publisher','hookstride_prod_go_legacy')
          AND p.oid IN (to_regprocedure('hookstride_data.dashboard_read_scope_v3(bytea,uuid)'),
                        to_regprocedure('hookstride_data.dashboard_analytics_authority_v3(bytea,uuid)'))
          AND has_function_privilege(r.oid,p.oid,'EXECUTE')
    )
    AND has_column_privilege('hookstride_data.workspace_escrow_authority','id','SELECT')
    AND has_column_privilege('hookstride_data.workspace_escrow_authority','singleton','SELECT');
$$;

REVOKE ALL ON FUNCTION hookstride_data.api_contract_ready_v3() FROM PUBLIC,
 hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION hookstride_data.api_contract_ready_v3() TO hookstride_prod_go_api;

-- Each new data routine is independently scope-fenced and read-only. No
-- direct table grants and no additional role. Private helper execution
-- remains exclusively with the owner via the SECURITY DEFINER entrypoint.
REVOKE ALL ON FUNCTION
 hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint),
 hookstride_data.api_advanced_analytics_v3(bytea,uuid,text),
 hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer),
 hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb),
 hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid),
 hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)
 FROM PUBLIC,hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;
REVOKE ALL ON FUNCTION hookstride_data.dashboard_read_scope_v3(bytea,uuid),
 hookstride_data.dashboard_analytics_authority_v3(bytea,uuid)
 FROM PUBLIC,hookstride_prod_go_api,hookstride_prod_go_worker,hookstride_prod_go_publisher,hookstride_prod_go_legacy;
GRANT EXECUTE ON FUNCTION
 hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint),
 hookstride_data.api_advanced_analytics_v3(bytea,uuid,text),
 hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer),
 hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb),
 hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid),
 hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)
 TO hookstride_prod_go_api;

CREATE OR REPLACE FUNCTION hookstride_data.api_contract_ready()
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 SELECT hookstride_data.api_contract_ready_inventory(false)
     OR hookstride_data.api_contract_ready_inventory(true)
     OR hookstride_data.api_contract_ready_v3();
$$;
REVOKE ALL ON FUNCTION hookstride_data.api_contract_ready() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION hookstride_data.api_contract_ready() TO hookstride_prod_go_api;
