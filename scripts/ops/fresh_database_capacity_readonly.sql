-- Review-only PostgreSQL metadata; no DB/role/object creation or changes.
-- Owner chooses and reviews a DISTINCT empty prospective DB name.
-- Pins below are the owner's actual historical old DB name/OID.
BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SET LOCAL statement_timeout = '10s';
SET LOCAL lock_timeout = '2s';
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL row_security = off;

WITH pins AS (
    SELECT 'hookstride'::name AS old_db,
           'hookstride_release2_fresh'::name AS new_db,
           16384::oid AS old_oid
), old_database AS (
    SELECT d.oid, d.datdba, d.datallowconn
    FROM pg_catalog.pg_database d, pins WHERE d.datname=pins.old_db
), new_database AS (
    SELECT d.oid, d.datdba, d.datallowconn
    FROM pg_catalog.pg_database d, pins WHERE d.datname=pins.new_db
), admin AS (
    SELECT oid, rolcreatedb, rolcreaterole, rolsuper, rolbypassrls
    FROM pg_catalog.pg_roles WHERE rolname=current_user
), go_roles AS (
    SELECT oid, rolname, rolcanlogin, rolsuper, rolcreaterole, rolcreatedb,
           rolreplication, rolbypassrls, rolinherit
    FROM pg_catalog.pg_roles
    WHERE rolname IN ('hookstride_prod_go_api','hookstride_prod_go_worker',
                      'hookstride_prod_go_legacy','hookstride_prod_go_publisher')
)
SELECT
    current_database()=pins.old_db AS connected_to_old_database,
    current_database()=pins.new_db AS connected_to_prospective_database,
    current_user=session_user AS direct_authenticated_role,
    pins.old_db<>pins.new_db AS distinct_requested_names,
    coalesce((SELECT oid=pins.old_oid FROM old_database),false) AS old_oid_matches,
    EXISTS(SELECT FROM new_database) AS prospective_database_exists,
    (SELECT oid::bigint FROM new_database) AS prospective_database_oid,
    coalesce((SELECT oid<>pins.old_oid FROM new_database),false) AS prospective_oid_distinct,
    coalesce((SELECT datdba=admin.oid FROM new_database),false) AS current_role_owns_prospective,
    (SELECT datallowconn FROM new_database) AS prospective_connect_allowed,
    admin.rolcreatedb AS can_create_database,
    admin.rolcreaterole AS can_create_roles,
    admin.rolsuper AS role_superuser,
    admin.rolbypassrls AS role_bypass_rls,
    (SELECT count(*) FROM go_roles) AS existing_go_role_count,
    (SELECT count(*) FROM go_roles r WHERE NOT r.rolcanlogin OR r.rolsuper OR
        r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls OR r.rolinherit OR
        EXISTS(SELECT FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid) OR
        EXISTS(SELECT FROM pg_catalog.pg_auth_members m WHERE m.roleid=r.oid AND (
            m.inherit_option OR m.set_option OR NOT m.admin_option OR NOT EXISTS (
                SELECT FROM pg_catalog.pg_roles a WHERE a.oid=m.member
                AND (a.rolsuper OR a.rolcreaterole)))) OR
        EXISTS(SELECT FROM pg_catalog.pg_db_role_setting s WHERE s.setrole=r.oid) OR
        EXISTS(SELECT FROM pg_catalog.pg_shdepend d WHERE d.refclassid='pg_authid'::regclass
            AND d.refobjid=r.oid AND d.classid<>'pg_auth_members'::regclass))
        AS unsafe_go_role_count,
    (SELECT count(*) FROM go_roles r, old_database d
        WHERE has_database_privilege(r.oid,d.oid,'CONNECT')) AS go_roles_with_old_db_connect,
    false AS provider_capacity_or_cost_verified,
    false AS authorizes_creation_or_cutover
FROM pins CROSS JOIN admin;

-- Run while connected to the pinned OLD database to inspect actual user-schema
-- old object access for any already-existing Go roles. If role count is zero,
-- no future role has been verified; zero is not proof of future denial.
WITH pins AS (
    SELECT 'hookstride'::name AS old_db, 16384::oid AS old_oid
), old_target AS (
    SELECT current_database()=pins.old_db AND EXISTS(SELECT FROM pg_catalog.pg_database d
        WHERE d.datname=pins.old_db AND d.oid=pins.old_oid) AS verified FROM pins
), go_roles AS (
    SELECT oid FROM pg_catalog.pg_roles
    WHERE rolname IN ('hookstride_prod_go_api','hookstride_prod_go_worker',
                      'hookstride_prod_go_legacy','hookstride_prod_go_publisher')
), old_user_namespaces AS (
    SELECT oid FROM pg_catalog.pg_namespace
    WHERE nspname <> 'information_schema' AND left(nspname,3)<>'pg_'
)
SELECT old_target.verified AS old_object_check_target_matches,
    (SELECT count(*) FROM go_roles) AS roles_observed,
    CASE WHEN old_target.verified THEN (
        SELECT count(*) FROM go_roles r CROSS JOIN pg_catalog.pg_class c CROSS JOIN old_user_namespaces p
        WHERE c.relnamespace=p.oid AND c.relkind IN ('r','p','v','m','f')
        AND (has_table_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            OR has_any_column_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
    ) END AS old_table_privileged_pairs,
    CASE WHEN old_target.verified THEN (
        SELECT count(*) FROM go_roles r CROSS JOIN pg_catalog.pg_class c CROSS JOIN old_user_namespaces p
        WHERE c.relnamespace=p.oid AND c.relkind='S'
        AND has_sequence_privilege(r.oid,c.oid,'USAGE,SELECT,UPDATE')
    ) END AS old_sequence_privileged_pairs,
    CASE WHEN old_target.verified THEN (
        SELECT count(*) FROM go_roles r CROSS JOIN pg_catalog.pg_proc f CROSS JOIN old_user_namespaces p
        WHERE f.pronamespace=p.oid AND has_function_privilege(r.oid,f.oid,'EXECUTE')
    ) END AS old_user_routine_execute_pairs,
    CASE WHEN old_target.verified THEN (
        SELECT count(*) FROM go_roles r CROSS JOIN old_user_namespaces p
        WHERE has_schema_privilege(r.oid,p.oid,'CREATE')
    ) END AS old_user_schema_create_privileged_pairs,
    false AS future_role_denial_proven
FROM old_target;

-- Run only from an existing authorized connection to prospective DB; if not
-- connected there, NULLs prevent mistaking old DB inventory for empty proof.
WITH pins AS (
    SELECT 'hookstride'::name AS old_db, 'hookstride_release2_fresh'::name AS new_db, 16384::oid AS old_oid
), fresh_target AS (
    SELECT current_database()=pins.new_db AND pins.old_db<>pins.new_db
        AND EXISTS(SELECT FROM pg_catalog.pg_database d WHERE d.datname=pins.old_db AND d.oid=pins.old_oid)
        AND EXISTS(SELECT FROM pg_catalog.pg_database d WHERE d.datname=pins.new_db AND d.oid<>pins.old_oid)
        AS verified FROM pins
)
SELECT fresh_target.verified AS fresh_empty_check_target_matches,
    CASE WHEN fresh_target.verified THEN (
        SELECT count(*) FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','S','v','m','f','c')
    ) END AS fresh_public_relations,
    CASE WHEN fresh_target.verified THEN (
        SELECT count(*) FROM pg_catalog.pg_proc p
        JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
    ) END AS fresh_public_routines,
    CASE WHEN fresh_target.verified THEN (
        SELECT count(*) FROM pg_catalog.pg_type t
        JOIN pg_catalog.pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public'
    ) END AS fresh_public_types,
    CASE WHEN fresh_target.verified THEN (
        SELECT count(*) FROM pg_catalog.pg_namespace
        WHERE nspname NOT IN ('public','information_schema') AND left(nspname,3)<>'pg_'
    ) END AS fresh_other_user_schemas,
    CASE WHEN fresh_target.verified THEN
        has_schema_privilege(current_user,'public','USAGE')
        AND has_schema_privilege(current_user,'public','CREATE')
    END AS current_role_can_migrate_public,
    false AS authorizes_database_creation_or_cutover
FROM fresh_target;
ROLLBACK;
