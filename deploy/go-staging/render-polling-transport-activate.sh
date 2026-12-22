#!/usr/bin/env bash
# Render only. Use the verified schema owner after all reviewed
# application versions are deployed and actual distinct role checks succeed.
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
target=${1:-}
if [[ ! "$target" =~ ^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$ || "$target" == "00000000-0000-0000-0000-000000000000" ]]; then
    echo "Expected a nonzero fleet target UUID." >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/../.." && pwd)
printf '\\set ON_ERROR_STOP on\nBEGIN;\nSET LOCAL lock_timeout = '\''5s'\'';\nSET LOCAL statement_timeout = '\''30s'\'';\nSELECT set_config('\''hookstride.polling_install_target'\'', '\''%s'\'', true);\n' "$target"
printf "SELECT set_config('hookstride.polling_install_database','%s',true);\n" "$database"
cat <<'SQL'
DO $activate$
BEGIN
    IF current_database()<>current_setting('hookstride.polling_install_database')
        OR current_user<>session_user
        OR current_user<>(SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='hookstride_data')
        OR NOT EXISTS(SELECT FROM hookstride_data.workspace_escrow_authority WHERE singleton
            AND id=current_setting('hookstride.polling_install_target')::uuid)
        OR NOT EXISTS(SELECT FROM hookstride_data.polling_runtime_receipts
            WHERE target_id=current_setting('hookstride.polling_install_target')::uuid
              AND login_oid=to_regrole('hookstride_go_polling_runtime')::oid
              AND expires_at>clock_timestamp() AND protocol='lease_v1')
        OR NOT has_function_privilege('hookstride_go_polling_runtime',
            'hookstride_data.poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)','EXECUTE')
        OR NOT has_function_privilege('hookstride_go_polling_runtime',
            'hookstride_data.poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)','EXECUTE')
        OR has_function_privilege('hookstride_go_polling_runtime',
            'hookstride_data.poll_runtime_ack(bytea,uuid,uuid,uuid,bigint)','EXECUTE')
        OR (current_database()='hookstride' AND (
            NOT has_function_privilege('hookstride_go_polling_runtime',
                'hookstride_data.polling_lease_public_ready(uuid)','EXECUTE')
            OR NOT has_function_privilege('hookstride_go_polling_runtime',
                'hookstride_data.poll_runtime_lease_renew(bytea,uuid,uuid,uuid,uuid,bigint)','EXECUTE')
        ))
        OR NOT has_function_privilege('hookstride_go_polling_control',
            'hookstride_data.polling_project_capability(uuid,uuid,uuid,uuid)','EXECUTE')
        OR NOT has_function_privilege('hookstride_go_fleet_publisher',
            'hookstride_data.publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb)',
            'EXECUTE')
        OR NOT has_function_privilege('hookstride_go_fleet_worker',
            'hookstride_data.prune_commissioned_history(uuid)','EXECUTE')
        OR NOT EXISTS(SELECT FROM pg_trigger
            WHERE tgrelid='hookstride_data.destinations'::regclass
              AND tgname='destination_transport_identity_guard' AND tgenabled IN ('O','A'))
        OR NOT EXISTS(SELECT FROM pg_trigger t
            WHERE t.tgrelid='hookstride_data.polling_items'::regclass
              AND t.tgname='polling_item_owner_guard' AND t.tgenabled IN ('O','A')
              AND (SELECT attnum FROM pg_attribute
                   WHERE attrelid=t.tgrelid AND attname='position')=ANY(t.tgattr::smallint[]))
        OR NOT EXISTS(SELECT FROM pg_trigger
            WHERE tgrelid='hookstride_data.polling_group_leases'::regclass
              AND tgname='polling_group_lease_identity_guard' AND tgenabled IN ('O','A'))
        OR NOT EXISTS(SELECT FROM pg_trigger
            WHERE tgrelid='hookstride_data.delivery_outbox'::regclass
              AND tgname='http_outbox_transport_guard' AND tgenabled IN ('O','A'))
        OR NOT EXISTS(SELECT FROM pg_trigger
            WHERE tgrelid='hookstride_data.destination_delivery'::regclass
              AND tgname='http_delivery_config_transport_guard' AND tgenabled IN ('O','A'))
    THEN
        RAISE EXCEPTION 'Refusing to activate polling on an unverified fleet target';
    END IF;
    IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='hookstride_data.destinations'::regclass
            AND conname='go_destination_transport_valid' AND convalidated) THEN
        ALTER TABLE hookstride_data.destinations DROP CONSTRAINT go_destination_http_transport_only;
        ALTER TABLE hookstride_data.destinations ADD CONSTRAINT go_destination_transport_valid
            CHECK (transport IN ('http','polling'));
    END IF;
END;
$activate$;
SQL
# Same function signature/owner and existing worker grant. No new broad grants.
cat "$root/dataplane/delivery_retention_authority.sql"
cat <<'SQL'
SET LOCAL search_path = pg_catalog;
INSERT INTO hookstride_data.polling_transport_install_receipt(target_id,protocol,retention_digest)
SELECT id,'lease_v1',sha256(convert_to(pg_get_functiondef(to_regprocedure(
    'hookstride_data.prune_commissioned_history(uuid)'
)), 'UTF8')) FROM hookstride_data.workspace_escrow_authority
WHERE singleton AND current_database()='hookstride'
  AND id=current_setting('hookstride.polling_install_target')::uuid
ON CONFLICT(target_id) DO UPDATE
SET protocol=EXCLUDED.protocol,retention_digest=EXCLUDED.retention_digest,installed_at=clock_timestamp();
COMMIT;
SQL
