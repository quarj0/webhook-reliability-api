"""Read-only readiness for the existing restricted staging replay publisher."""

PUBLISHER_LOGIN = "hookstride_go_fleet_publisher"
STAGING_DATABASE = "hookstride_go_staging"


class ReplayPublisherIdentityError(Exception):
    """The supplied restricted connection did not prove its target identity."""


def replay_publisher_ready(publisher, expected_target_id):
    """Never invoke an absent or partially installed optional procedure."""
    if (
        publisher.info.user != PUBLISHER_LOGIN
        or publisher.info.dbname != STAGING_DATABASE
    ):
        raise ReplayPublisherIdentityError("The replay publisher identity does not match staging.")

    with publisher.transaction(), publisher.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '3s'")
        # Check catalog OIDs (without schema-qualified regclass/regprocedure
        # casts: pre-install restricted logins may not have schema USAGE)
        # rather than directly invoking a possibly missing
        # function (which emits an undefined_function PostgreSQL error). All
        # three original reviewed functions must exist under the target owner
        # with their pinned definer search path and nondelegable EXECUTE.
        cursor.execute("""
            WITH namespace AS (
                SELECT oid FROM pg_namespace WHERE nspname='hookstride_data'
            ), login AS (
                SELECT current_database()='hookstride_go_staging'
                    AND current_user=session_user
                    AND current_user='hookstride_go_fleet_publisher'
                    AND EXISTS (SELECT FROM pg_roles r WHERE r.rolname=current_user
                        AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolbypassrls
                            OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolinherit)
                        AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid))
                    AND coalesce(has_schema_privilege(
                        current_user,(SELECT oid FROM namespace),'USAGE'),false)
                    AND NOT coalesce(has_schema_privilege(
                        current_user,(SELECT oid FROM namespace),'CREATE'),true) AS valid
            ), functions AS (
                SELECT expected.name, CASE WHEN p.oid IS NULL THEN false ELSE coalesce(
                    p.prosecdef
                    AND p.proowner=(SELECT relowner FROM pg_class
                        WHERE relnamespace=(SELECT oid FROM namespace)
                            AND relname='projects' AND relkind='r')
                    AND p.proconfig=ARRAY['search_path=pg_catalog']
                    AND has_function_privilege(current_user,p.oid,'EXECUTE')
                    AND NOT has_function_privilege(current_user,p.oid,'EXECUTE WITH GRANT OPTION')
                    AND EXISTS (
                        SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                        WHERE a.grantor=p.proowner AND a.grantee=current_user::regrole::oid
                            AND a.privilege_type='EXECUTE' AND NOT a.is_grantable)
                    AND NOT EXISTS (
                        SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                        WHERE a.grantor IS DISTINCT FROM p.proowner
                            OR a.privilege_type <> 'EXECUTE'
                            OR (a.grantee <> p.proowner AND (
                                a.grantee <> current_user::regrole::oid OR a.is_grantable))
                    ),false) END AS valid
                FROM (VALUES ('staging_replay_publisher_target',0),
                    ('publish_scheduled_replay',3),('publish_recovery_replay',3)
                ) AS expected(name,arity)
                LEFT JOIN pg_proc p ON p.pronamespace=(SELECT oid FROM namespace)
                    AND p.proname=expected.name AND p.prokind='f'
                    AND p.pronargs=expected.arity AND (expected.arity=0 OR (
                        p.proargtypes[0]='pg_catalog.uuid'::regtype::oid
                        AND p.proargtypes[1]='pg_catalog.int8'::regtype::oid
                        AND p.proargtypes[2]='pg_catalog.jsonb'::regtype::oid))
            )
            SELECT (SELECT valid FROM login) AND coalesce(bool_and(valid) FILTER (
                    WHERE name='staging_replay_publisher_target'),false),
                (SELECT valid FROM login) AND coalesce(bool_and(valid),false)
            FROM functions
        """)
        receipt = cursor.fetchone()
        if receipt is None or receipt[0] is not True:
            return False
        # If the identity procedure itself is safe, verify it even when one
        # of the other publisher functions is absent or drifted. A different
        # target cannot be misclassified as an optional missing capability.
        cursor.execute("SELECT hookstride_data.staging_replay_publisher_target()")
        if cursor.fetchone() != (expected_target_id,):
            raise ReplayPublisherIdentityError(
                "The replay publisher identity does not match staging."
            )
    return receipt[1] is True
