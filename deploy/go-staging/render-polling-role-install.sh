#!/usr/bin/env bash
# Render reviewable fleet role SQL only. Never execute or alter role credentials.
set -euo pipefail
database=hookstride_go_staging
if [[ "${1:-}" == "--production" ]]; then
    database=hookstride
    shift
fi
if [[ "$#" -ne 1 ]]; then
    echo "Usage: $0 [--production] <verified fleet target UUID>" >&2
    exit 2
fi
target=$1
if [[ ! "$target" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] || [[ "$target" == "00000000-0000-0000-0000-000000000000" ]]; then
  echo "Expected a nonzero fleet target UUID." >&2
  exit 1
fi
root=$(cd "$(dirname "$0")/../.." && pwd)
printf '\\set ON_ERROR_STOP on\nBEGIN;\nSET LOCAL lock_timeout = '\''5s'\'';\nSET LOCAL statement_timeout = '\''60s'\'';\nSELECT set_config('\''hookstride.polling_install_target'\'', '\''%s'\'', true);\n' "$target"
printf "SELECT set_config('hookstride.polling_install_database','%s',true);\n" "$database"
cat <<'SQL'
DO $preflight$
DECLARE
    role_oid oid;
    login_name text;
BEGIN
    IF current_database() <> current_setting('hookstride.polling_install_database')
        OR current_user <> session_user
        OR current_user <> (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='hookstride_data')
        OR current_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
        OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
            IS DISTINCT FROM current_setting('hookstride.polling_install_target')::uuid
        OR to_regprocedure('hookstride_data.poll_with_credential_bounded(bytea,uuid,uuid,uuid,integer,integer)') IS NULL
        OR NOT EXISTS(SELECT FROM pg_roles WHERE rolname='hookstride_go_fleet_publisher' AND rolcanlogin
          AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication))
    THEN
        RAISE EXCEPTION 'Refusing to install polling in an unverified fleet target';
    END IF;
    FOREACH login_name IN ARRAY ARRAY['hookstride_go_polling_control','hookstride_go_polling_runtime']
    LOOP
        SELECT oid INTO role_oid FROM pg_roles WHERE rolname=login_name AND rolcanlogin
            AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication);
        IF role_oid IS NULL OR login_name=current_user
            OR EXISTS(SELECT FROM pg_auth_members WHERE member=role_oid)
            OR has_schema_privilege(role_oid,'hookstride_data','CREATE')
            OR EXISTS (
                SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p','v','m','f')
                AND (has_table_privilege(role_oid,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR has_any_column_privilege(role_oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
            )
        THEN
            RAISE EXCEPTION 'Polling requires two existing isolated logins without direct data access';
        END IF;
    END LOOP;
END;
$preflight$;
SQL
for file in polling_control_authority polling_runtime_authority polling_role_readiness polling_lease_schema polling_leases polling_projection; do
  cat "$root/dataplane/$file.sql"
done
cat <<'SQL'
GRANT USAGE ON SCHEMA hookstride_data
TO hookstride_go_polling_control,hookstride_go_polling_runtime,hookstride_go_fleet_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.polling_control_ready(uuid),
    hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid),
    hookstride_data.polling_control_inventory(uuid,uuid),
    hookstride_data.polling_control_create_group(uuid,uuid,text,integer),
    hookstride_data.polling_control_delete_group(uuid,uuid,uuid,text),
    hookstride_data.polling_control_list_credentials(uuid,uuid,uuid,uuid,integer),
    hookstride_data.polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz),
    hookstride_data.polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz),
    hookstride_data.polling_control_revoke(uuid,uuid,uuid,uuid)
TO hookstride_go_polling_control;
REVOKE EXECUTE ON FUNCTION hookstride_data.polling_runtime_ready(uuid),
    hookstride_data.poll_runtime_batch(bytea,uuid,uuid,uuid,integer,integer),
    hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint) FROM hookstride_go_polling_runtime;
GRANT EXECUTE ON FUNCTION hookstride_data.polling_lease_runtime_ready(uuid),
    hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer),
    hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint),
    hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint),
    hookstride_data.polling_lease_public_ready(uuid)
TO hookstride_go_polling_runtime;
GRANT EXECUTE ON FUNCTION hookstride_data.polling_publisher_ready(uuid),
    hookstride_data.publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb)
TO hookstride_go_fleet_publisher;
-- Refuse existing over-grants without changing unrelated authorities.
DO $postflight$
BEGIN
    IF EXISTS (
        SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.prosecdef AND
        (
            (
                has_function_privilege('hookstride_go_polling_control',p.oid,'EXECUTE')
                AND NOT(p.oid=ANY(ARRAY[
                    'hookstride_data.polling_control_ready(uuid)'::regprocedure::oid,
                    'hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid)'::regprocedure::oid,
                    'hookstride_data.polling_control_inventory(uuid,uuid)'::regprocedure::oid,
                    'hookstride_data.polling_control_create_group(uuid,uuid,text,integer)'::regprocedure::oid,
                    'hookstride_data.polling_control_delete_group(uuid,uuid,uuid,text)'::regprocedure::oid,
                    'hookstride_data.polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)'::regprocedure::oid,
                    'hookstride_data.polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)'::regprocedure::oid,
                    'hookstride_data.polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)'::regprocedure::oid,
                    'hookstride_data.polling_control_revoke(uuid,uuid,uuid,uuid)'::regprocedure::oid
                ]))
            ) OR (
                has_function_privilege('hookstride_go_polling_runtime',p.oid,'EXECUTE')
                AND NOT(p.oid=ANY(ARRAY[
                    'hookstride_data.polling_lease_runtime_ready(uuid)'::regprocedure::oid,
                    'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)'::regprocedure::oid,
                    'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)'::regprocedure::oid,
                    'hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint)'::regprocedure::oid,
                    'hookstride_data.polling_lease_public_ready(uuid)'::regprocedure::oid
                ]))
            )
        )
    ) THEN
        RAISE EXCEPTION 'Refusing to install over-granted polling roles';
    END IF;
END;
$postflight$;
COMMIT;
SQL
