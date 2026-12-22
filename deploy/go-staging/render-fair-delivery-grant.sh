#!/bin/sh
# Render a reviewed dev-only transaction; never execute it from this script.
set -eu
target=${1:-}
if [ "$#" -ne 1 ] || ! printf '%s\n' "$target" | grep -Eq '^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$'; then
    echo "Usage: $0 EXPECTED_STAGING_TARGET_UUID" >&2
    exit 2
fi
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
cat <<SQL
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL hookstride.fair_target = '$target';
DO \$\$
BEGIN
    IF current_database() <> 'hookstride_go_staging' OR current_user <> session_user
       OR current_user <> (SELECT pg_get_userbyid(relowner)
           FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM current_setting('hookstride.fair_target')::uuid
       OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname='hookstride_go_fleet_worker'
           AND rolcanlogin AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
    THEN
        RAISE EXCEPTION 'Wrong staging database, owner, target or worker';
    END IF;
END;
\$\$;
COMMIT;
SQL
# Build the bounded lane indexes without blocking the live outbox writers.
sed 's/CREATE INDEX IF NOT EXISTS/CREATE INDEX CONCURRENTLY IF NOT EXISTS/g'     "$root/dataplane/delivery_fair_indexes.sql"
cat <<'SQL'
BEGIN;
SET LOCAL lock_timeout = '5s';
GRANT EXECUTE ON FUNCTION hookstride_data.fair_delivery_scheduler_ready(uuid),
    hookstride_data.next_fair_delivery_scope(uuid,boolean)
TO hookstride_go_fleet_worker;
COMMIT;
SQL
