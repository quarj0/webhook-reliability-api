#!/usr/bin/env bash
# Disposable pinned old-source/forward-source rehearsal only, never a deployment.
set -Eeuo pipefail
umask 077
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "${GITHUB_ACTIONS:-}" == true ]]
[[ "${GITHUB_REPOSITORY:-}" == quarj0/webhook-reliability-api ]]
[[ "${DATABASE_URL:-}" == postgresql://ci:disposable-bootstrap-fixture@127.0.0.1:*'/hookstride_production_fixture' ]]
[[ "${PG_CONTAINER:-}" =~ ^[a-f0-9]{64}$ ]]
root="$(pwd)"
old="$root/legacy-schema-proof"
new="$root/webhooks-schema-proof"
test "$(git -C "$old" rev-parse HEAD)" = bab9ce489390120bca35f9a77ac869ddfe8aed57
test "$(git -C "$new" rev-parse HEAD)" = a75f66a05a410fdc79b0314c575ebbb5d4a7671f
work="$(mktemp -d "$RUNNER_TEMP/reviewed-webhooks.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT
cp "$root/apps/controlplane/management/commands/production_expand_schema.py" "$old/apps/controlplane/management/commands/"
cp "$root/scripts/ops/production_forward_manifest.py" "$old/scripts/ops/"
cd "$old"
export WEBHOOK_SIGNING_KEYS='{"fixture":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}'
export WEBHOOK_SIGNING_ACTIVE_KEY_ID=fixture
uv sync --frozen --all-groups
uv run --frozen python manage.py migrate --noinput
uv run --frozen python manage.py shell -c '
from datetime import date
from apps.webhooks.models import Account, Project, Endpoint, APIKey, UsageMonthly
a=Account.objects.create(name="Fixture",slug="fixture")
p=Project.objects.create(account=a,name="Fixture",slug="fixture")
Endpoint.objects.bulk_create([Endpoint(project=p,name="before",url="https://example.invalid")])
k,raw=APIKey.issue(project=p,name="before")
assert k.scopes is None and k.matches(raw)
UsageMonthly.objects.create(project=p,period_start=date(2026,1,1),events_ingested=7,go_events_ingested=3)
print("PASS: exact old runtime legacy key, HTTP destination and usage before expansion")
'
# Copy only eight pinned migration blobs into the isolated old-source checkout.
python3 - "$new" <<'PY'
from pathlib import Path
import subprocess
import shutil
import sys
expected = {
    "0021_scoped_event_key_issuance": "852800cc81f6eedb767feb625e57c6b614bd654c",
    "0022_endpoint_auto_replay_policy_foundation": "b17ac47f756dac0a2561825c5412292a5d539f0b",
    "0023_endpoint_signing_protocol": "04702f0400cee187f62a8340bd84f780ec0b601a",
    "0024_polling_destination_transport": "f0245a87243b9da40f9e8176dca9da7e6b0003f7",
    "0025_scoped_project_key_issuance": "7866c4a62c44d3f57afeec722e4b0924c8b96f8e",
    "0026_scoped_project_resource_keys": "ed31702a36520ebed6dbb2c99677f345b63b456a",
    "0021_legacy_overlap_defaults": "a54747b179be73c587edc38be71d2308be9fd157",
    "0027_join_legacy_defaults_and_scoped_keys": "02919b23b188b882e82fe63afe17253dd27bc4fc",
}
root = Path(sys.argv[1]) / "apps/webhooks/migrations"
for name, digest in expected.items():
    src = root / (name + ".py")
    dst = Path("apps/webhooks/migrations") / src.name
    assert not dst.exists() and not dst.is_symlink()
    assert src.is_file() and not src.is_symlink()
    assert subprocess.check_output(["git", "hash-object", str(src)]).decode().strip() == digest
    shutil.copyfile(src, dst)
PY
export REVIEWED_WEBHOOKS_MANIFEST="$work/manifest.json"
uv run --frozen python manage.py shell -c '
import hashlib, inspect, json, os, subprocess
from pathlib import Path
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from scripts.ops.production_forward_manifest import validate
exe=MigrationExecutor(connection)
plan=exe.migration_plan(exe.loader.graph.leaf_nodes())
entries=[]
for migration,reverse in plan:
    source=Path(inspect.getsourcefile(type(migration)))
    assert not reverse and migration.atomic and not migration.replaces
    entries.append({
        "app":migration.app_label,"name":migration.name,
        "blob_sha":subprocess.check_output(["git","hash-object",str(source)]).decode().strip(),
        "source_sha256":hashlib.sha256(source.read_bytes()).hexdigest(),
        "operations":[type(op).__name__ for op in migration.operations],
    })
assert len(entries)==8 and all(item["app"]=="webhooks" for item in entries)
manifest=validate({
    "schema_version":1,"old_revision":"bab9ce489390120bca35f9a77ac869ddfe8aed57",
    "candidate_revision":"a75f66a05a410fdc79b0314c575ebbb5d4a7671f",
    "database":"hookstride_production_fixture",
    "compatibility_proof_sha256":hashlib.sha256(b"disposable isolated fixture only").hexdigest(),
    "migrations":entries,
})
Path(os.environ["REVIEWED_WEBHOOKS_MANIFEST"]).write_text(json.dumps(manifest,sort_keys=True,separators=(",",":")))
'
cmd=(uv run --frozen python manage.py production_expand_schema --expected-database hookstride_production_fixture)
if "${cmd[@]}"; then exit 1; fi
manifest="$(cat "$REVIEWED_WEBHOOKS_MANIFEST")"
wrong="$(python3 -c 'import json,sys;d=json.load(sys.stdin);e=next(e for e in d["migrations"] if "RemoveConstraint" in e["operations"]);e["source_sha256"]="0"*64;print(json.dumps(d))' < "$REVIEWED_WEBHOOKS_MANIFEST")"
if "${cmd[@]}" --reviewed-forward-manifest "$wrong"; then exit 1; fi
wrong_order="$(python3 -c 'import json,sys;d=json.load(sys.stdin);d["migrations"].reverse();print(json.dumps(d))' < "$REVIEWED_WEBHOOKS_MANIFEST")"
if "${cmd[@]}" --reviewed-forward-manifest "$wrong_order"; then exit 1; fi
sql() {
    docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=1 -U ci -d hookstride_production_fixture "$@"
}
test "$(sql -Atc 'SELECT current_database()')" = hookstride_production_fixture
sql -c 'ALTER TABLE public.webhooks_apikey DROP CONSTRAINT wh_api_key_legacy_scope_only, ADD CONSTRAINT wh_api_key_legacy_scope_only CHECK(scopes IS NULL AND is_active IS NOT NULL)'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c 'ALTER TABLE public.webhooks_apikey DROP CONSTRAINT wh_api_key_legacy_scope_only, ADD CONSTRAINT wh_api_key_legacy_scope_only CHECK(scopes IS NULL)'
"${cmd[@]}" --reviewed-forward-manifest "$manifest" > "$work/inspection.json"
digest="$(python3 -c 'import json,sys;d=json.load(sys.stdin);assert len(d["migrations"])==8 and not d["applied"];print(d["plan_sha256"])' < "$work/inspection.json")"
if "${cmd[@]}" --reviewed-forward-manifest "$manifest" --apply-plan wrong; then exit 1; fi
"${cmd[@]}" --reviewed-forward-manifest "$manifest" --apply-plan "$digest"
"${cmd[@]}" --reviewed-forward-manifest "$manifest" | python3 -c 'import json,sys;assert json.load(sys.stdin)["migrations"]==[]'
uv run --frozen python manage.py shell -c '
from datetime import date
from rest_framework.exceptions import PermissionDenied
from django.db import connection, IntegrityError, transaction
from apps.webhooks.models import Project, Endpoint, APIKey, UsageMonthly
p=Project.objects.get(slug="fixture")
old=APIKey.objects.get(project=p,name="before")
replacement,raw=APIKey.issue(project=p,name="after",replacing=old)
assert replacement.scopes is None and replacement.matches(raw)
old.refresh_from_db()
assert old.revoked_at and not old.is_active
try:
    APIKey.issue(project=p,name="scoped",scopes=["events:read"])
except PermissionDenied:
    pass
else:
    raise AssertionError("Old runtime enabled scoped issuance")
Endpoint.objects.bulk_create([Endpoint(project=p,name="after",url="https://example.invalid")])
u=UsageMonthly.objects.get(project=p,period_start=date(2026,1,1))
assert (u.events_ingested,u.go_events_ingested)==(7,3)
u.events_ingested=8
u.save(update_fields=["events_ingested"])
with connection.cursor() as c:
    c.execute("SELECT count(*) FROM webhooks_endpoint WHERE project_id=%s AND transport=%s AND signing_protocol=%s",[p.pk,"http","hookstride_hmac"])
    assert c.fetchone()==(2,)
    c.execute("INSERT INTO webhooks_usagemonthly (project_id,period_start,events_ingested,monthly_plan_events,delivery_attempts,events_delivered,events_failed,updated_at) VALUES (%s,%s,0,NULL,0,0,0,now()) RETURNING go_events_ingested",[p.pk,date(2026,2,1)])
    assert c.fetchone()==(0,)
try:
    with transaction.atomic():
        APIKey.objects.filter(project=p,name="after").update(scopes=["events:read"])
except IntegrityError:
    pass
else:
    raise AssertionError("Immutable key grant guard failed")
print("PASS: old runtime legacy replacement, HTTP insert, scoped deny, literal zero DB default and immutable scope")
'
# Same-name valid-but-weaker CHECKs must not pass an empty-plan inspection.
scope_def="$(sql -Atc "SELECT pg_get_constraintdef(oid,true) FROM pg_constraint WHERE conname='wh_api_key_project_scopes_v3' AND conrelid='public.webhooks_apikey'::regclass")"
transport_def="$(sql -Atc "SELECT pg_get_constraintdef(oid,true) FROM pg_constraint WHERE conname='wh_endpoint_transport_fields_valid' AND conrelid='public.webhooks_endpoint'::regclass")"
sql -c 'ALTER TABLE public.webhooks_apikey DROP CONSTRAINT wh_api_key_project_scopes_v3, ADD CONSTRAINT wh_api_key_project_scopes_v3 CHECK(true)'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c "ALTER TABLE public.webhooks_apikey DROP CONSTRAINT wh_api_key_project_scopes_v3, ADD CONSTRAINT wh_api_key_project_scopes_v3 $scope_def"
sql -c 'ALTER TABLE public.webhooks_endpoint DROP CONSTRAINT wh_endpoint_transport_fields_valid, ADD CONSTRAINT wh_endpoint_transport_fields_valid CHECK(true)'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c "ALTER TABLE public.webhooks_endpoint DROP CONSTRAINT wh_endpoint_transport_fields_valid, ADD CONSTRAINT wh_endpoint_transport_fields_valid $transport_def"
# A no-op function preserves name, security, owner, trigger enabled state and search path.
scope_function="$(sql -Atc "SELECT pg_get_functiondef('public.hookstride_immutable_project_key_grants()'::regprocedure)")"
sql -c 'CREATE OR REPLACE FUNCTION public.hookstride_immutable_project_key_grants() RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $$ BEGIN RETURN NEW; END; $$'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c "$scope_function"
# Changing firing columns while retaining trigger name/function must fail.
trigger_def="$(sql -Atc "SELECT pg_get_triggerdef(oid,true) FROM pg_trigger WHERE tgname='wh_immutable_project_key_grants' AND tgrelid='public.webhooks_apikey'::regclass")"
sql -c 'DROP TRIGGER wh_immutable_project_key_grants ON public.webhooks_apikey; CREATE TRIGGER wh_immutable_project_key_grants BEFORE UPDATE OF project_id ON public.webhooks_apikey FOR EACH ROW EXECUTE FUNCTION public.hookstride_immutable_project_key_grants()'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c "DROP TRIGGER wh_immutable_project_key_grants ON public.webhooks_apikey; $trigger_def"
validator_def="$(sql -Atc "SELECT pg_get_functiondef('public.hookstride_project_scope_set_valid(jsonb)'::regprocedure)")"
sql -c 'CREATE OR REPLACE FUNCTION public.hookstride_project_scope_set_valid(grants jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path TO pg_catalog AS $$ SELECT true $$'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c "$validator_def"
sql -c 'ALTER TABLE public.webhooks_apikey DISABLE TRIGGER wh_immutable_project_key_grants'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest"; then exit 1; fi
sql -c 'ALTER TABLE public.webhooks_apikey ENABLE TRIGGER wh_immutable_project_key_grants'
"${cmd[@]}" --reviewed-forward-manifest "$manifest" | python3 -c 'import json,sys;assert json.load(sys.stdin)["migrations"]==[]'
echo 'Same-name weakened checks, trigger/function/validator drift and disabled trigger all refused, exact catalog restored PASS'
