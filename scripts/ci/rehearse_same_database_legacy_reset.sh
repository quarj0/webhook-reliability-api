#!/usr/bin/env bash
# Only disposable explicit fixture. Never connect to a production database.
set -Eeuo pipefail
test "${SAME_DB_SYNTHETIC:-}" = 1
test "${FIXTURE_HOST:-}" = 127.0.0.1
[[ "${FIXTURE_PORT:-}" =~ ^[0-9]+$ ]]
test -n "${REVIEW_ROOT:-}"
test -n "${LEGACY_ROOT:-}"
test -n "${FIXTURE_PYTHON:-}"
test -n "${FIXTURE_TMP:-}"
export DJANGO_DEBUG=1 DJANGO_SETTINGS_MODULE=config.settings HOOKSTRIDE_API_DEV=0 PYTHONDONTWRITEBYTECODE=1
export WEBHOOK_SIGNING_KEYS='{"k1":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}' WEBHOOK_SIGNING_ACTIVE_KEY_ID=k1 WEBHOOK_INGRESS_ENCRYPTION_KEY=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
export DATABASE_URL="postgresql://fixture:synthetic-only@127.0.0.1:$FIXTURE_PORT/hookstride?sslmode=disable"
export PGPASSWORD=synthetic-only-bootstrap
psql=(psql -X -h 127.0.0.1 -p "$FIXTURE_PORT" -U fixture_bootstrap -v ON_ERROR_STOP=1)
test "$("${psql[@]}" -d hookstride -Atc 'SELECT oid FROM pg_database WHERE datname=current_database()')" = 16384
test "$FIXTURE_PORT" != 5432
test "$("${psql[@]}" -d hookstride -Atc "SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace")" = 0
test "$("${psql[@]}" -d hookstride -Atc "SELECT current_user='fixture_bootstrap' AND session_user=current_user")" = t
"${psql[@]}" -d postgres -q <<'SQL'
CREATE ROLE fixture LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD 'synthetic-only';
CREATE ROLE fixture_backup NOLOGIN NOSUPERUSER;
ALTER DATABASE hookstride OWNER TO fixture;
SQL
renderer="$REVIEW_ROOT/scripts/ops/render_same_database_legacy_reset.py"
cd "$LEGACY_ROOT"
"$FIXTURE_PYTHON" -B manage.py migrate --noinput >"$FIXTURE_TMP/migration.log" 2>&1
"$FIXTURE_PYTHON" -B manage.py shell -c 'from apps.webhooks.models import Account; Account.objects.create(name="synthetic",slug="synthetic")' >/dev/null
"${psql[@]}" -d hookstride -q -c 'GRANT SELECT ON public.webhooks_account TO fixture_backup'
python3 -B "$renderer" --mode inventory > "$FIXTURE_TMP/inventory.sql"
# The owner-installed legacy RLS hardening was not in archived migrations.
# A clean migration fixture before these exact flags is NOT the live profile.
"${psql[@]}" -d hookstride -f "$FIXTURE_TMP/inventory.sql" > "$FIXTURE_TMP/no-rls.log" 2>&1
python3 - "$FIXTURE_TMP/no-rls.log" <<'PY'
import json,sys
d=json.loads(next(x.split("HOOKSTRIDE_LEGACY_RESET_INVENTORY:",1)[1]
                  for x in open(sys.argv[1]) if "HOOKSTRIDE_LEGACY_RESET_INVENTORY:" in x))
assert d["expected_scope_matches"] is False and d["row_security_tables"] == 0
PY
# Only the disposable fixture is changed to reproduce the observed live roster.
"${psql[@]}" -d hookstride -q <<'SQL'
ALTER TABLE public.auth_group ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_group_permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_permission ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_user ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_user_groups ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_user_user_permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.controlplane_accountmembership ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.controlplane_controltoken ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.controlplane_externalconsumeridentity ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.controlplane_projectsubscription ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.controlplane_subscriptionevent ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.django_admin_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.django_content_type ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.django_migrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.django_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ingress_eventroute ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ingress_incomingdelivery ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ingress_incomingmessage ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ingress_incomingsource ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ingress_referencebinding ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_account ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_apikey ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_deliveryattempt ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_endpoint ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_project ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_usagemonthly ENABLE ROW LEVEL SECURITY;
SQL
"${psql[@]}" -d hookstride -f "$FIXTURE_TMP/inventory.sql" > "$FIXTURE_TMP/inventory.log" 2>&1 || { cat "$FIXTURE_TMP/inventory.log"; exit 1; }
grep HOOKSTRIDE_LEGACY_RESET_INVENTORY "$FIXTURE_TMP/inventory.log"
python3 - "$FIXTURE_TMP/inventory.log" <<'PY' > "$FIXTURE_TMP/pins.txt"
import json,sys
line=next(x for x in open(sys.argv[1]) if "HOOKSTRIDE_LEGACY_RESET_INVENTORY:" in x)
d=json.loads(line.split("HOOKSTRIDE_LEGACY_RESET_INVENTORY:",1)[1])
assert d["expected_scope_matches"] and d["other_client_sessions"]==0
assert d["row_security_tables"]==27 and d["forced_rls_tables"]==0
assert d["exact_rls_profile_matches"] and d["policies"]==0
print(d["cluster_pin_sha256"]);print(d["catalog_sha256"]);print(d["app_object_owner_oid"])
PY
mapfile -t pins < "$FIXTURE_TMP/pins.txt"
if test -n "${FIXTURE_PG_CONTAINER:-}"; then
    [[ "$FIXTURE_PG_CONTAINER" =~ ^[a-f0-9]{64}$ ]]
    test "$(docker exec "$FIXTURE_PG_CONTAINER" psql -U fixture_bootstrap -d hookstride -Atc 'SHOW server_version_num')" = 180007
    docker exec "$FIXTURE_PG_CONTAINER" pg_dump -U fixture_bootstrap -d hookstride --format=custom --schema=public > "$FIXTURE_TMP/fake-only.dump"
    docker cp "$FIXTURE_TMP/fake-only.dump" "$FIXTURE_PG_CONTAINER:/tmp/hookstride-fixture-only.dump"
    docker exec "$FIXTURE_PG_CONTAINER" pg_restore --list /tmp/hookstride-fixture-only.dump > "$FIXTURE_TMP/full.list"
else
    pg_dump -h 127.0.0.1 -p "$FIXTURE_PORT" -U fixture_bootstrap -d hookstride --format=custom --schema=public > "$FIXTURE_TMP/fake-only.dump"
    pg_restore --list "$FIXTURE_TMP/fake-only.dump" > "$FIXTURE_TMP/full.list"
fi
backup=$(sha256sum "$FIXTURE_TMP/fake-only.dump" | cut -d ' ' -f1)
grep -vE '^[0-9]+;[[:space:]]+[0-9]+[[:space:]]+[0-9]+[[:space:]]+SCHEMA[[:space:]]+-[[:space:]]+public[[:space:]]' "$FIXTURE_TMP/full.list" > "$FIXTURE_TMP/restore.list"
python3 -B "$renderer" --mode reset --cluster-pin "${pins[0]}" --catalog-sha "${pins[1]}" --owner-oid "${pins[2]}" --backup-sha "$backup" --proof-sha "$(printf 'synthetic-only proof'|sha256sum|cut -d ' ' -f1)" --confirm owner-approved-reset-only-exact-hookstride-test-tables-after-restored-backup --fence owner-verified-all-old-ingress-writers-and-restarts-fenced > "$FIXTURE_TMP/reset.sql"
# Refuse the same RLS count on a different table, as well as FORCE or a policy.
"${psql[@]}" -d hookstride -q <<'SQL'
ALTER TABLE public.webhooks_account DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.support_supportticket ENABLE ROW LEVEL SECURITY;
SQL
if "${psql[@]}" -d hookstride -f "$FIXTURE_TMP/reset.sql" >"$FIXTURE_TMP/rls-swap-refusal.log" 2>&1; then
    echo 'ERROR same-count but wrong RLS roster accepted'; exit 1
fi
test "$("${psql[@]}" -d hookstride -Atc 'SELECT count(*) FROM public.webhooks_account')" = 1
"${psql[@]}" -d hookstride -q <<'SQL'
ALTER TABLE public.support_supportticket DISABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_account ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.webhooks_account FORCE ROW LEVEL SECURITY;
SQL
if "${psql[@]}" -d hookstride -f "$FIXTURE_TMP/reset.sql" >"$FIXTURE_TMP/force-rls-refusal.log" 2>&1; then
    echo 'ERROR forced RLS accepted'; exit 1
fi
test "$("${psql[@]}" -d hookstride -Atc 'SELECT count(*) FROM public.webhooks_account')" = 1
"${psql[@]}" -d hookstride -q <<'SQL'
ALTER TABLE public.webhooks_account NO FORCE ROW LEVEL SECURITY;
CREATE POLICY synthetic_policy ON public.webhooks_account USING (false);
SQL
if "${psql[@]}" -d hookstride -f "$FIXTURE_TMP/reset.sql" >"$FIXTURE_TMP/policy-refusal.log" 2>&1; then
    echo 'ERROR extra policy accepted'; exit 1
fi
test "$("${psql[@]}" -d hookstride -Atc 'SELECT count(*) FROM public.webhooks_account')" = 1
"${psql[@]}" -d hookstride -q -c 'DROP POLICY synthetic_policy ON public.webhooks_account'
"${psql[@]}" -d hookstride -q -c 'CREATE TABLE public.unrelated_fixture(id integer)'
if "${psql[@]}" -d hookstride -f "$FIXTURE_TMP/reset.sql" >"$FIXTURE_TMP/refusal.log" 2>&1; then echo 'ERROR extra table reset accepted'; exit 1; fi
test "$("${psql[@]}" -d hookstride -Atc 'SELECT count(*) FROM public.webhooks_account')" = 1
test "$("${psql[@]}" -d hookstride -Atc "SELECT to_regclass('public.unrelated_fixture') IS NOT NULL")" = t
"${psql[@]}" -d hookstride -q -c 'DROP TABLE public.unrelated_fixture'
# Database-level DDL event trigger is out of the table/object list; must refuse.
"${psql[@]}" -d hookstride -q <<'SQL'
CREATE FUNCTION pg_catalog.synthetic_event_trigger() RETURNS event_trigger LANGUAGE plpgsql
AS $$ BEGIN RETURN; END $$;
CREATE EVENT TRIGGER synthetic_event_trigger ON ddl_command_start
EXECUTE FUNCTION pg_catalog.synthetic_event_trigger();
SQL
if "${psql[@]}" -d hookstride -f "$FIXTURE_TMP/reset.sql" >"$FIXTURE_TMP/event-refusal.log" 2>&1; then
    echo 'ERROR event trigger reset accepted'; exit 1
fi
test "$("${psql[@]}" -d hookstride -Atc 'SELECT count(*) FROM public.webhooks_account')" = 1
"${psql[@]}" -d hookstride -q <<'SQL'
DROP EVENT TRIGGER synthetic_event_trigger;
DROP FUNCTION pg_catalog.synthetic_event_trigger();
SQL
"${psql[@]}" -d hookstride -f "$FIXTURE_TMP/reset.sql" >"$FIXTURE_TMP/reset.log" 2>&1 || { cat "$FIXTURE_TMP/reset.log"; exit 1; }
grep HOOKSTRIDE_TEST_SCHEMA_RESET_ONLY "$FIXTURE_TMP/reset.log"
test "$("${psql[@]}" -d hookstride -Atc "SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace")" = 0
test "$("${psql[@]}" -d hookstride -Atc 'SELECT oid FROM pg_database WHERE datname=current_database()')" = 16384
test "$FIXTURE_PORT" != 5432
test "$("${psql[@]}" -d hookstride -Atc "SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace")" = 0
test "$("${psql[@]}" -d hookstride -Atc "SELECT current_user='fixture_bootstrap' AND session_user=current_user")" = t
if test -n "${FIXTURE_PG_CONTAINER:-}"; then
    docker cp "$FIXTURE_TMP/restore.list" "$FIXTURE_PG_CONTAINER:/tmp/hookstride-fixture-only.list"
    docker exec "$FIXTURE_PG_CONTAINER" pg_restore -U fixture_bootstrap -d hookstride --single-transaction --exit-on-error --use-list=/tmp/hookstride-fixture-only.list /tmp/hookstride-fixture-only.dump >/dev/null
else
    pg_restore -h 127.0.0.1 -p "$FIXTURE_PORT" -U fixture_bootstrap -d hookstride --single-transaction --exit-on-error --use-list="$FIXTURE_TMP/restore.list" "$FIXTURE_TMP/fake-only.dump" >/dev/null
fi
test "$("${psql[@]}" -d hookstride -Atc 'SELECT count(*) FROM public.webhooks_account')" = 1
test "$("${psql[@]}" -d hookstride -Atc "SELECT has_table_privilege('fixture_backup','public.webhooks_account','SELECT')")" = t
"${psql[@]}" -d hookstride -f "$FIXTURE_TMP/inventory.sql" >"$FIXTURE_TMP/restored.log" 2>&1
grep HOOKSTRIDE_LEGACY_RESET_INVENTORY "$FIXTURE_TMP/restored.log"
python3 - "$FIXTURE_TMP/restored.log" "${pins[1]}" <<'PY'
import json,sys
line=next(x for x in open(sys.argv[1]) if "HOOKSTRIDE_LEGACY_RESET_INVENTORY:" in x)
d=json.loads(line.split("HOOKSTRIDE_LEGACY_RESET_INVENTORY:",1)[1])
assert d["expected_scope_matches"] and d["catalog_sha256"] == sys.argv[2]
assert d["exact_rls_profile_matches"] and d["row_security_tables"]==27
assert d["forced_rls_tables"]==0 and d["policies"]==0
print("PASS: exact archived 4552257 catalog, unrelated table refusal, atomic 51-table RESTRICT reset same OID, full custom restore original owner/ACL/catalog and synthetic data")
PY
