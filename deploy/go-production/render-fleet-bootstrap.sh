#!/bin/sh
# Render an operator-reviewed transaction only; never connect to PostgreSQL.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "Usage: $0 EXPECTED_PRODUCTION_DATABASE EXPECTED_GO_TARGET_UUID [--create-roles|--precreated-roles]" >&2
    exit 2
fi
database=$1
target=$2
mode=${3:-combined}
case "$mode" in
    combined|--create-roles) precreated=false ;;
    --precreated-roles) precreated=true ;;
    *) echo "Unknown bootstrap mode." >&2; exit 2 ;;
esac
if ! printf '%s\n' "$database" | grep -Eq '^[a-zA-Z_][a-zA-Z0-9_]{0,62}$' ||
    [ "$database" = hookstride_go_staging ]; then
    echo "Expected a production database identifier, not staging." >&2
    exit 2
fi
if ! printf '%s\n' "$target" | grep -Eq '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'; then
    echo "Expected a pinned Go database identity UUID." >&2
    exit 2
fi
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
cat <<SQL
\\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL hookstride.bootstrap_database = '$database';
SET LOCAL hookstride.bootstrap_target = '$target';
SET LOCAL hookstride.bootstrap_precreated = '$precreated';
SQL
if [ "$mode" = --create-roles ]; then
    # Separate authenticated database administrator: no application role escalation.
    cat <<'SQL'
SET LOCAL search_path = pg_catalog;
DO $$
BEGIN
    IF current_database() <> current_setting('hookstride.bootstrap_database')
       OR current_user <> session_user
       OR current_setting('session_replication_role') <> 'origin'
       OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname = current_user
                      AND (rolsuper OR rolcreaterole))
       OR to_regclass('public.webhooks_account') IS NULL
       OR to_regclass('public.webhooks_project') IS NULL
       OR to_regclass('public.billing_workspacegoallocation') IS NULL
       OR to_regclass('hookstride_data.workspace_escrow_authority') IS NULL
       OR current_user = (SELECT pg_get_userbyid(relowner)
                          FROM pg_class WHERE oid = 'hookstride_data.projects'::regclass)
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM current_setting('hookstride.bootstrap_target')::uuid
       OR to_regclass('hookstride_data.compatible_delivery_logins') IS NOT NULL
       OR EXISTS (SELECT FROM hookstride_data.projects)
       OR EXISTS (SELECT FROM hookstride_data.events)
       OR EXISTS (SELECT FROM hookstride_data.delivery_outbox)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grants)
       OR EXISTS (SELECT FROM hookstride_data.api_keys)
       OR EXISTS (SELECT FROM hookstride_data.acceptance_receipts)
       OR EXISTS (SELECT FROM hookstride_data.inbound_receipts)
       OR EXISTS (SELECT FROM pg_roles WHERE rolname IN (
           'hookstride_prod_go_api', 'hookstride_prod_go_worker',
           'hookstride_prod_go_legacy', 'hookstride_prod_go_publisher'
       )) THEN
        RAISE EXCEPTION 'Wrong administrator, database, pin or existing fleet roles';
    END IF;
END;
$$;
SQL
    cat "$root/deploy/go-production/fleet-roles.sql"
    cat <<'SQL'
-- Production may intentionally revoke PUBLIC CONNECT. Only these three
-- runtime logins need access to the shared database; legacy stays inert.
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO hookstride_prod_go_api, hookstride_prod_go_worker, hookstride_prod_go_publisher', current_database());
    IF NOT (has_database_privilege('hookstride_prod_go_api', current_database(), 'CONNECT')
            AND has_database_privilege('hookstride_prod_go_worker', current_database(), 'CONNECT')
            AND has_database_privilege('hookstride_prod_go_publisher', current_database(), 'CONNECT')) THEN
        RAISE EXCEPTION 'Restricted runtime login CONNECT provisioning refused';
    END IF;
END;
$$;
SQL
    printf '\nCOMMIT;\n'
    exit 0
fi
cat <<SQL
DO \$\$
BEGIN
    IF current_database() <> current_setting('hookstride.bootstrap_database')
       OR to_regclass('public.webhooks_project') IS NULL
       OR to_regclass('public.webhooks_account') IS NULL
       OR to_regclass('public.billing_workspacegoallocation') IS NULL
       OR NOT has_table_privilege(current_user, 'public.webhooks_project', 'SELECT')
       OR NOT has_table_privilege(current_user, 'public.webhooks_project', 'UPDATE')
       OR NOT has_table_privilege(current_user, 'public.webhooks_account', 'SELECT')
       OR NOT has_table_privilege(current_user, 'public.webhooks_account', 'UPDATE')
       OR NOT has_table_privilege(current_user, 'public.billing_workspacegoallocation', 'SELECT')
       OR NOT has_table_privilege(current_user, 'public.billing_workspacegoallocation', 'UPDATE')
       OR current_user <> session_user
       OR current_setting('session_replication_role') <> 'origin'
       OR current_user <> (SELECT pg_get_userbyid(relowner)
           FROM pg_class WHERE oid = 'hookstride_data.projects'::regclass)
       OR (SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton)
          IS DISTINCT FROM current_setting('hookstride.bootstrap_target')::uuid THEN
        RAISE EXCEPTION 'Wrong shared database, identity, or schema owner';
    END IF;
END;
\$\$;
LOCK TABLE hookstride_data.projects, hookstride_data.delivery_outbox
    IN ACCESS EXCLUSIVE MODE;
DO \$\$
BEGIN
    -- Fresh production installation only. No migration of active Go tenants,
    -- grants, historic events or keys is implicit in this transaction.
    IF EXISTS (SELECT FROM hookstride_data.projects)
       OR EXISTS (SELECT FROM hookstride_data.delivery_outbox)
       OR EXISTS (SELECT FROM hookstride_data.events)
       OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grants)
       OR EXISTS (SELECT FROM hookstride_data.api_keys)
       OR EXISTS (SELECT FROM hookstride_data.acceptance_receipts)
       OR EXISTS (SELECT FROM hookstride_data.inbound_receipts) THEN
        RAISE EXCEPTION 'Nonempty Go schema requires explicit reconciliation';
    END IF;
    -- A separate administrator can precreate only the four pristine logins.
    -- Reject partial sets, privileged attributes, memberships/role settings,
    -- object ownership and unexpected ACLs anywhere in the cluster. The only
    -- ACL allowed before the owner phase is exact shared-DB CONNECT for the
    -- three live runtime roles, without grant option.
    IF current_setting('hookstride.bootstrap_precreated')::boolean THEN
        IF (SELECT count(*) FROM pg_roles WHERE rolname IN (
                'hookstride_prod_go_api', 'hookstride_prod_go_worker',
                'hookstride_prod_go_legacy', 'hookstride_prod_go_publisher'
            )) <> 4
            OR EXISTS (
                SELECT FROM pg_roles r WHERE r.rolname IN (
                    'hookstride_prod_go_api', 'hookstride_prod_go_worker',
                    'hookstride_prod_go_legacy', 'hookstride_prod_go_publisher'
                ) AND (
                    NOT r.rolcanlogin OR r.rolsuper OR r.rolcreaterole
                    OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls OR r.rolinherit
                    OR EXISTS (SELECT FROM pg_auth_members m WHERE m.member = r.oid)
                    -- PostgreSQL 16+ may grant the creator ADMIN OPTION only.
                    -- Never allow direct/indirect use of the runtime role by others.
                    OR EXISTS (
                        SELECT FROM pg_auth_members m
                        WHERE m.roleid = r.oid AND (
                            m.inherit_option OR m.set_option OR NOT m.admin_option
                            OR NOT EXISTS (SELECT FROM pg_roles a WHERE a.oid = m.member
                                           AND (a.rolsuper OR a.rolcreaterole))
                        )
                    )
                    OR EXISTS (SELECT FROM pg_db_role_setting s WHERE s.setrole = r.oid)
                    OR EXISTS (
                        SELECT FROM pg_shdepend d
                        WHERE d.refclassid = 'pg_authid'::regclass AND d.refobjid = r.oid
                          AND d.classid <> 'pg_auth_members'::regclass
                          AND NOT (
                            d.classid = 'pg_database'::regclass
                            AND d.dbid = 0 AND d.objsubid = 0 AND d.deptype = 'a'
                            AND d.objid = (SELECT oid FROM pg_database WHERE datname = current_database())
                            AND r.rolname IN ('hookstride_prod_go_api', 'hookstride_prod_go_worker',
                                              'hookstride_prod_go_publisher')
                            AND EXISTS (
                                SELECT FROM pg_database db
                                CROSS JOIN LATERAL aclexplode(db.datacl) acl
                                WHERE db.oid = d.objid AND acl.grantee = r.oid
                                  AND acl.privilege_type = 'CONNECT' AND NOT acl.is_grantable
                            )
                            AND NOT EXISTS (
                                SELECT FROM pg_database db
                                CROSS JOIN LATERAL aclexplode(db.datacl) acl
                                WHERE db.oid = d.objid AND (
                                    acl.grantor = r.oid OR (acl.grantee = r.oid AND (
                                        acl.privilege_type <> 'CONNECT' OR acl.is_grantable
                                    ))
                                )
                            )
                          )
                    )
                    OR (r.rolname <> 'hookstride_prod_go_legacy'
                        AND NOT has_database_privilege(r.oid, current_database(), 'CONNECT'))
                )
            ) THEN
            RAISE EXCEPTION 'Precreated fleet logins must be complete, restricted and pristine';
        END IF;
    ELSIF EXISTS (SELECT FROM pg_roles WHERE rolname IN (
        'hookstride_prod_go_worker', 'hookstride_prod_go_legacy',
        'hookstride_prod_go_publisher', 'hookstride_prod_go_api'
    )) THEN
        RAISE EXCEPTION 'Existing fleet roles require inspection; refusing partial bootstrap';
    END IF;
    IF to_regclass('hookstride_data.compatible_delivery_logins') IS NOT NULL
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
    "$root/dataplane/delivery_retention_authority.sql"
cat <<'SQL'

-- Refresh verifies the entire active target workspace, including unexpected
-- project bindings. Keep this bounded by workspace rather than scanning the fleet.
CREATE INDEX IF NOT EXISTS workspace_intake_projects_workspace_idx
    ON hookstride_data.workspace_intake_projects (workspace_id, project_id);

-- No passwords or worker compatibility attestation are installed here.
-- API login receives only target-identity and scoped routine execution.
-- Never extend it with direct operational table grants.
SQL
if [ "$mode" = combined ]; then
    cat "$root/deploy/go-production/fleet-roles.sql"
fi
cat <<'SQL'
GRANT USAGE ON SCHEMA hookstride_data TO hookstride_prod_go_api, hookstride_prod_go_worker;
GRANT SELECT (singleton, id) ON hookstride_data.workspace_escrow_authority
    TO hookstride_prod_go_api, hookstride_prod_go_worker;
-- The schema initializer installs these static, read-only entrypoints.
GRANT EXECUTE ON FUNCTION hookstride_data.api_event_details(bytea, uuid[]),
    hookstride_data.api_event_list(bytea, text, text, text, text, text, text, integer,
        timestamptz, timestamptz, bigint, bigint, boolean, text, text),
    hookstride_data.api_event_stats(bytea)
    TO hookstride_prod_go_api;
GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid)
    TO hookstride_prod_go_worker;
GRANT SELECT ON hookstride_data.projects, hookstride_data.destinations,
    hookstride_data.destination_delivery, hookstride_data.delivery_outbox,
    hookstride_data.events TO hookstride_prod_go_worker;
GRANT UPDATE (lease_token, available_at, payload_contract_snapshot, completed_attempts),
    DELETE ON hookstride_data.delivery_outbox TO hookstride_prod_go_worker;
GRANT SELECT, INSERT, UPDATE ON hookstride_data.destination_circuits,
    hookstride_data.destination_dispatch_limits TO hookstride_prod_go_worker;
GRANT SELECT, INSERT, DELETE ON hookstride_data.destination_permits
    TO hookstride_prod_go_worker;
GRANT INSERT(project_id,last_sequence), UPDATE(last_sequence), SELECT(last_sequence,project_id)
    ON hookstride_data.recovery_notice_sequences TO hookstride_prod_go_worker;
GRANT INSERT(project_id,sequence,destination_id,generation,kind,event_id)
    ON hookstride_data.recovery_notices TO hookstride_prod_go_worker;
GRANT INSERT ON hookstride_data.delivery_attempts TO hookstride_prod_go_worker;
GRANT UPDATE(status) ON hookstride_data.events TO hookstride_prod_go_worker;
-- Deliberately no compatibility attestation here: only an operator who has
-- verified the actual worker binary may attest the login.
SQL
cat "$root/dataplane/production_publisher_grants.sql" \
    "$root/dataplane/production_publisher_configuration.sql" \
    "$root/dataplane/production_publisher_refresh.sql" \
    "$root/dataplane/production_publisher_initial_free.sql" \
    "$root/dataplane/production_api_acceptance.sql" \
    "$root/dataplane/production_api_inbound.sql" \
    "$root/dataplane/production_api_reads.sql" \
    "$root/dataplane/production_api_readiness.sql"
printf '\nCOMMIT;\n'
