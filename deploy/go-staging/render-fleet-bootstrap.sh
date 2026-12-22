#!/bin/sh
# Render an operator-reviewed staging-only transaction; do not execute it here.
set -eu
if [ "$#" -ne 1 ]; then
    echo "Usage: $0 EXPECTED_STAGING_TARGET_UUID" >&2
    exit 2
fi
target=$1
if ! printf '%s\n' "$target" | grep -Eq '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'; then
    echo "Expected a database identity UUID." >&2
    exit 2
fi
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
cat <<SQL
\\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL hookstride.bootstrap_target = '$target';
DO \$\$
BEGIN
    IF current_database() <> 'hookstride_go_staging'
       OR current_user <> session_user
       OR current_user <> (SELECT pg_get_userbyid(relowner)
           FROM pg_class WHERE oid = 'hookstride_data.projects'::regclass)
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM current_setting('hookstride.bootstrap_target')::uuid THEN
        RAISE EXCEPTION 'Wrong staging database, identity, or owner';
    END IF;
END;
\$\$;
LOCK TABLE hookstride_data.projects, hookstride_data.delivery_outbox
    IN ACCESS EXCLUSIVE MODE;
DO \$\$
BEGIN
    IF EXISTS (SELECT FROM hookstride_data.projects WHERE active)
       OR EXISTS (SELECT FROM hookstride_data.delivery_outbox) THEN
        RAISE EXCEPTION 'Active Go projects or queued deliveries require explicit reconciliation';
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname IN (
        'hookstride_go_fleet_worker', 'hookstride_go_fleet_legacy', 'hookstride_go_fleet_publisher'
    )) OR to_regclass('hookstride_data.compatible_delivery_logins') IS NOT NULL
       OR to_regprocedure('hookstride_data.prune_commissioned_history(uuid)') IS NOT NULL
       OR EXISTS (SELECT FROM pg_constraint
          WHERE conrelid = 'hookstride_data.projects'::regclass
            AND conname = 'projects_paid_pending_inert') THEN
        RAISE EXCEPTION 'Existing fleet objects require inspection; refusing partial bootstrap';
    END IF;
END;
\$\$;
SQL
cat "$root/dataplane/paid_pending_publisher_draft.sql" \
    "$root/dataplane/delivery_claim_authority_draft.sql" \
    "$root/dataplane/delivery_retention_authority.sql"     "$root/dataplane/delivery_fair_schedule.sql"     "$root/dataplane/delivery_fair_indexes.sql"
cat <<'SQL'

-- Login names alone confer no access. The legacy and publisher identities
-- have no password and are not deployed; set only the new worker password
-- interactively after this transaction succeeds.
CREATE ROLE hookstride_go_fleet_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE hookstride_go_fleet_legacy LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE hookstride_go_fleet_publisher LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
GRANT USAGE ON SCHEMA hookstride_data TO hookstride_go_fleet_worker;
GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid),
    hookstride_data.fair_delivery_scheduler_ready(uuid),
    hookstride_data.next_fair_delivery_scope(uuid,boolean)
    TO hookstride_go_fleet_worker;
GRANT SELECT ON hookstride_data.projects, hookstride_data.destinations,
    hookstride_data.destination_delivery, hookstride_data.delivery_outbox,
    hookstride_data.events TO hookstride_go_fleet_worker;
GRANT UPDATE (lease_token, available_at, payload_contract_snapshot, completed_attempts),
    DELETE ON hookstride_data.delivery_outbox TO hookstride_go_fleet_worker;
GRANT SELECT, INSERT, UPDATE ON hookstride_data.destination_circuits,
    hookstride_data.destination_dispatch_limits TO hookstride_go_fleet_worker;
GRANT SELECT, INSERT, DELETE ON hookstride_data.destination_permits
    TO hookstride_go_fleet_worker;
GRANT INSERT(project_id,last_sequence), UPDATE(last_sequence), SELECT(last_sequence,project_id)
    ON hookstride_data.recovery_notice_sequences TO hookstride_go_fleet_worker;
GRANT INSERT(project_id,sequence,destination_id,generation,kind,event_id)
    ON hookstride_data.recovery_notices TO hookstride_go_fleet_worker;
GRANT INSERT ON hookstride_data.delivery_attempts TO hookstride_go_fleet_worker;
GRANT UPDATE(status) ON hookstride_data.events TO hookstride_go_fleet_worker;
-- Deliberately no compatibility attestation here: only an operator who has
-- verified the actual worker binary may attest the login.
COMMIT;
SQL
