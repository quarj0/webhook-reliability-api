#!/usr/bin/env bash
# Render SQL only. Never invoke psql or deploy automatically.
set -euo pipefail
target=${1:?pass the approved staging fleet target identity}
if [[ ! "$target" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
  echo "Expected a staging fleet target UUID." >&2
  exit 1
fi
root=$(cd "$(dirname "$0")/../.." && pwd)
printf "\\\\set ON_ERROR_STOP on\nBEGIN;\nSET LOCAL lock_timeout = '5s';\nSET LOCAL statement_timeout = '60s';\nSELECT set_config('hookstride.replay_install_target', '%s', true);\n" "$target"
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
CREATE TABLE hookstride_data.staging_replay_worker_receipt (
    login_oid oid NOT NULL,
    epoch bigint NOT NULL CHECK (epoch > 0),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    PRIMARY KEY (login_oid, epoch)
);
REVOKE ALL ON TABLE hookstride_data.staging_replay_worker_receipt FROM PUBLIC;
CREATE FUNCTION hookstride_data.refresh_staging_replay_worker()
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $heartbeat$
DECLARE pinned_epoch text := current_setting('hookstride.delivery_epoch', true);
BEGIN
    IF current_database() <> 'hookstride_go_staging'
       OR session_user <> 'hookstride_go_fleet_worker'
       OR coalesce(pinned_epoch, '') !~ '^[1-9][0-9]{0,17}$'
       OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname=session_user
          AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication))
       OR has_table_privilege(session_user, 'hookstride_data.delivery_outbox', 'INSERT')
       OR has_column_privilege(session_user, 'hookstride_data.events', 'recovery_replay_count', 'UPDATE')
       OR NOT has_function_privilege(session_user, 'hookstride_data.reserve_scheduled_replay(uuid,uuid)', 'EXECUTE')
       OR NOT has_function_privilege(session_user, 'hookstride_data.advance_lease_replay(uuid,uuid,integer)', 'EXECUTE')
       OR NOT has_function_privilege(session_user, 'hookstride_data.due_scheduled_replay_destinations(uuid,integer)', 'EXECUTE')
       OR NOT has_function_privilege(session_user, 'hookstride_data.staging_replay_dispatch_allowed(uuid,uuid)', 'EXECUTE') THEN
        RETURN false;
    END IF;
    INSERT INTO hookstride_data.staging_replay_worker_receipt(login_oid, epoch, expires_at)
    VALUES (session_user::regrole::oid, pinned_epoch::bigint, clock_timestamp()+interval '90 seconds')
    ON CONFLICT (login_oid, epoch) DO UPDATE SET expires_at=EXCLUDED.expires_at;
    RETURN true;
END;
$heartbeat$;
REVOKE ALL ON FUNCTION hookstride_data.refresh_staging_replay_worker() FROM PUBLIC;

CREATE FUNCTION hookstride_data.staging_replay_dispatch_allowed(finishing_event uuid, finishing_lease uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $dispatch$
    SELECT current_database()='hookstride_go_staging'
       AND session_user='hookstride_go_fleet_worker'
       AND EXISTS (
        SELECT FROM hookstride_data.delivery_outbox o
        JOIN hookstride_data.events e ON (e.project_id,e.destination_id,e.id)=
            (o.scope_project,o.scope_destination,o.event_id)
        JOIN hookstride_data.projects p ON p.id=o.scope_project
        JOIN hookstride_data.destinations d ON (d.project_id,d.id)=(o.scope_project,o.scope_destination)
        JOIN hookstride_data.destination_delivery m ON (m.project_id,m.destination_id)=(d.project_id,d.id)
        JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
        JOIN hookstride_data.workspace_intake_grants g
          ON (g.workspace_id,g.allocation_id,g.allocation_epoch)=
             (w.workspace_id,p.delivery_authority_allocation_id,p.delivery_authority_grant_epoch)
        JOIN hookstride_data.workspace_intake_grant_projects gp
          ON (gp.allocation_id,gp.project_id)=(g.allocation_id,p.id)
        JOIN hookstride_data.staging_replay_worker_receipt r
          ON (r.login_oid,r.epoch)=(p.delivery_authority_login,p.delivery_authority_epoch)
        JOIN (
          SELECT project_id,destination_id,generation,epoch,policy,cap,expires_at
            FROM hookstride_data.scheduled_replay_projection
          UNION ALL
          SELECT project_id,destination_id,generation,epoch,policy,cap,expires_at
            FROM hookstride_data.recovery_replay_projection
        ) policy ON (policy.project_id,policy.destination_id)=(o.scope_project,o.scope_destination)
        WHERE o.event_id=finishing_event AND o.lease_token=finishing_lease
          AND e.status='delivering' AND e.replayed_from IS NULL
          AND p.active AND d.active AND p.config_expires_at>clock_timestamp()
          AND p.environment='production' AND d.transport='http'
          AND p.delivery_authority_login=session_user::regrole::oid
          AND p.delivery_authority_epoch::text=current_setting('hookstride.delivery_epoch',true)
          AND policy.epoch=p.delivery_authority_epoch AND policy.generation=p.config_generation
          AND o.auto_replay_policy=policy.policy AND e.recovery_policy=policy.policy
          AND m.auto_replay_policy=policy.policy AND m.auto_replay_config_digest=sha256(m.config)
          AND m.auto_replay_activated_at IS NOT NULL
          AND e.created_at>=m.auto_replay_activated_at
          AND e.recovery_failed_at>clock_timestamp()-interval '48 hours'
          AND e.recovery_replay_count BETWEEN 1 AND policy.cap
          AND g.sealed_at IS NULL
          AND LEAST(o.available_at,p.config_expires_at,m.expires_at,policy.expires_at,
                    r.expires_at,g.expires_at)>clock_timestamp()
    )
$dispatch$;
REVOKE ALL ON FUNCTION hookstride_data.staging_replay_dispatch_allowed(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION hookstride_data.staging_replay_publisher_target()
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $receipt$
    SELECT id FROM hookstride_data.workspace_escrow_authority
    WHERE singleton AND current_database() = 'hookstride_go_staging'
      AND session_user = 'hookstride_go_fleet_publisher'
$receipt$;
REVOKE ALL ON FUNCTION hookstride_data.staging_replay_publisher_target() FROM PUBLIC;
GRANT USAGE ON SCHEMA hookstride_data TO hookstride_go_fleet_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.staging_replay_publisher_target() TO hookstride_go_fleet_publisher;
GRANT EXECUTE ON FUNCTION hookstride_data.reserve_scheduled_replay(uuid,uuid),
    hookstride_data.due_scheduled_replay_destinations(uuid,integer),
    hookstride_data.advance_lease_replay(uuid,uuid,integer),
    hookstride_data.refresh_staging_replay_worker(),
    hookstride_data.staging_replay_dispatch_allowed(uuid,uuid) TO hookstride_go_fleet_worker;
GRANT EXECUTE ON FUNCTION hookstride_data.publish_scheduled_replay(uuid,bigint,jsonb),
    hookstride_data.publish_recovery_replay(uuid,bigint,jsonb) TO hookstride_go_fleet_publisher;
COMMIT;
SQL
