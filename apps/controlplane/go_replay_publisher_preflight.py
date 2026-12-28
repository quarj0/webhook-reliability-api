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
        # Check catalog OIDs rather than directly invoking a possibly missing
        # function (which emits an undefined_function PostgreSQL error). All
        # three original reviewed functions must exist under the target owner
        # with their pinned definer search path and nondelegable EXECUTE.
        cursor.execute("""
            SELECT current_database()='hookstride_go_staging'
                AND current_user=session_user
                AND current_user='hookstride_go_fleet_publisher'
                AND EXISTS (SELECT FROM pg_roles r WHERE r.rolname=current_user
                    AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolbypassrls
                        OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolinherit)
                    AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid))
                AND has_schema_privilege(current_user,'hookstride_data','USAGE')
                AND NOT has_schema_privilege(current_user,'hookstride_data','CREATE')
                AND coalesce(bool_and(
                    CASE WHEN p.oid IS NULL THEN false ELSE coalesce(
                        p.prosecdef
                        AND p.proowner=(SELECT relowner FROM pg_class
                            WHERE oid='hookstride_data.projects'::regclass)
                        AND p.proconfig=ARRAY['search_path=pg_catalog']
                        AND has_function_privilege(current_user,p.oid,'EXECUTE')
                        AND NOT has_function_privilege(
                            current_user,p.oid,'EXECUTE WITH GRANT OPTION'),false)
                    END
                ),false)
            FROM unnest(ARRAY[
                'hookstride_data.staging_replay_publisher_target()',
                'hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb)',
                'hookstride_data.publish_recovery_replay(uuid,bigint,jsonb)'
            ]) AS expected(signature)
            LEFT JOIN pg_proc p ON p.oid=to_regprocedure(expected.signature)
        """)
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT hookstride_data.staging_replay_publisher_target()")
        if cursor.fetchone() != (expected_target_id,):
            raise ReplayPublisherIdentityError(
                "The replay publisher identity does not match staging."
            )
    return True
