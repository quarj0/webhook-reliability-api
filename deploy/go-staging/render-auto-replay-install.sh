#!/usr/bin/env bash
# Render SQL only. Never invoke psql or deploy automatically.
set -euo pipefail
target=${1:?pass the approved staging fleet target identity}
if [[ ! "$target" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
  echo "Expected a staging fleet target UUID." >&2
  exit 1
fi
root=$(cd "$(dirname "$0")/../.." && pwd)
printf "BEGIN;\nSELECT set_config('hookstride.replay_install_target', '%s', true);\n" "$target"
cat <<'SQL'
DO $$
BEGIN
    IF current_database() <> 'hookstride_go_staging'
       OR current_user <> session_user
       OR current_user <> (SELECT pg_get_userbyid(relowner)
           FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
           IS DISTINCT FROM current_setting('hookstride.replay_install_target')::uuid
       OR to_regprocedure('hookstride_data.check_delivery_claim_login()') IS NULL
       OR (SELECT count(*) FROM pg_roles
           WHERE rolname IN ('hookstride_go_fleet_worker','hookstride_go_fleet_publisher')
             AND rolcanlogin AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)) <> 2 THEN
        RAISE EXCEPTION 'Refusing to install Auto-Replay in an unverified staging target';
    END IF;
END;
$$;
SQL
for file in scheduled_replay_reservation scheduled_replay_publication scheduled_replay_due lease_replay_recovery lease_replay_publication; do
  sed -e '/^BEGIN;$/d' -e '/^COMMIT;$/d' "$root/dataplane/experimental/$file.sql"
done
cat <<'SQL'
CREATE FUNCTION hookstride_data.staging_replay_publisher_target()
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $
    SELECT id FROM hookstride_data.workspace_escrow_authority
    WHERE singleton AND current_database() = 'hookstride_go_staging'
      AND session_user = 'hookstride_go_fleet_publisher'
$;
REVOKE ALL ON FUNCTION hookstride_data.staging_replay_publisher_target() FROM PUBLIC;
GRANT USAGE ON SCHEMA hookstride_data TO hookstride_go_fleet_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.staging_replay_publisher_target() TO hookstride_go_fleet_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.reserve_scheduled_replay(uuid,uuid),
    hookstride_data.due_scheduled_replay_destinations(uuid,integer),
    hookstride_data.advance_lease_replay(uuid,uuid,integer) TO hookstride_go_fleet_worker;
GRANT EXECUTE ON FUNCTION hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb),
    hookstride_data.publish_recovery_replay(uuid,bigint,jsonb) TO hookstride_go_fleet_publisher;
COMMIT;
SQL
