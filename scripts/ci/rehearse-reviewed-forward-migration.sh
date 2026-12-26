#!/usr/bin/env bash
# Disposable PG rehearsal only. Never run against a production database.
set -Eeuo pipefail
umask 077
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "${GITHUB_ACTIONS:-}" == true ]]
[[ "${GITHUB_REPOSITORY:-}" == quarj0/webhook-reliability-api ]]
[[ "${DATABASE_URL:-}" == postgresql://ci:disposable-bootstrap-fixture@127.0.0.1:*'/hookstride_production_fixture' ]]
fixture=apps/controlplane/migrations/9998_reviewed_forward_fixture.py
test ! -e "$fixture"
work="$(mktemp -d "$RUNNER_TEMP/reviewed-forward.XXXXXXXX")"
trap 'rm -f "$fixture"; rm -rf "$work"' EXIT
uv run --frozen python manage.py shell -c '
from pathlib import Path
from uuid import uuid4
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from apps.webhooks.models import Account, Project
from apps.controlplane.models import ProjectSubscription

leaves = MigrationExecutor(connection).loader.graph.leaf_nodes("controlplane")
assert len(leaves) == 1
slug = uuid4().hex
account = Account.objects.create(name="Disposable migration fixture", slug=slug)
project = Project.objects.create(account=account, name="Before", slug="before")
ProjectSubscription.objects.create(project=project, provider="manual", plan_code="free")
print(account.pk)
Path("apps/controlplane/migrations/9998_reviewed_forward_fixture.py").write_text(
    "from django.db import migrations, models\n"
    "def seed(apps, schema_editor):\n"
    "    apps.get_model(\"controlplane\", \"ReviewedForwardFixture\").objects.create(value=1)\n"
    "class Migration(migrations.Migration):\n"
    f"    dependencies = {leaves!r}\n"
    "    operations = [\n"
    "        migrations.CreateModel(name=\"ReviewedForwardFixture\", fields=[\n"
    "            (\"id\", models.BigAutoField(primary_key=True, serialize=False)),\n"
    "            (\"value\", models.IntegerField()),\n"
    "        ]),\n"
    "        migrations.AddConstraint(model_name=\"reviewedforwardfixture\", "
    "constraint=models.CheckConstraint(condition=models.Q(value__gte=0), "
    "name=\"reviewed_forward_fixture_nonnegative\")),\n"
    "        migrations.RunPython(seed, migrations.RunPython.noop),\n"
    "    ]\n"
)' | tail -1 > "$work/account-id"
python3 - "$fixture" "$work/manifest.json" <<'PY'
import hashlib
import json
import subprocess
import sys
from pathlib import Path
source, output = map(Path, sys.argv[1:])
manifest = {
    "schema_version": 1, "old_revision": "a" * 40, "candidate_revision": "b" * 40,
    "database": "hookstride_production_fixture",
    "compatibility_proof_sha256": hashlib.sha256(b"disposable PG fixture only").hexdigest(),
    "migrations": [{
        "app": "controlplane", "name": source.stem,
        "blob_sha": subprocess.check_output(["git", "hash-object", str(source)]).decode().strip(),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "operations": ["CreateModel", "AddConstraint", "RunPython"],
    }],
}
output.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
PY
cmd=(uv run --frozen python manage.py production_expand_schema --expected-database hookstride_production_fixture)
# No arbitrary Python or constraints via the ordinary automatic expansion.
if "${cmd[@]}"; then exit 1; fi
wrong="$(python3 -c 'import json,sys; d=json.load(sys.stdin); d["migrations"][0]["source_sha256"]="0"*64; print(json.dumps(d))' < "$work/manifest.json")"
if "${cmd[@]}" --reviewed-forward-manifest "$wrong"; then exit 1; fi
manifest="$(cat "$work/manifest.json")"
"${cmd[@]}" --reviewed-forward-manifest "$manifest" > "$work/inspection.json"
digest="$(python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["migrations"]==[["controlplane","9998_reviewed_forward_fixture"]] and not d["applied"]; print(d["plan_sha256"])' < "$work/inspection.json")"
if "${cmd[@]}" --reviewed-forward-manifest "$manifest" --apply-plan wrong; then exit 1; fi
"${cmd[@]}" --reviewed-forward-manifest "$manifest" --apply-plan "$digest"
"${cmd[@]}" --reviewed-forward-manifest "$manifest" | python3 -c 'import json,sys; assert json.load(sys.stdin)["migrations"]==[]'
"${cmd[@]}" | python3 -c 'import json,sys; assert json.load(sys.stdin)["migrations"]==[]'
if "${cmd[@]}" --reviewed-forward-manifest "$manifest" --apply-plan "$digest"; then exit 1; fi
export REVIEWED_FIXTURE_ACCOUNT="$(cat "$work/account-id")"
uv run --frozen python manage.py shell -c '
import os
from django.db import connection, IntegrityError, transaction
from apps.webhooks.models import Account, Project
from apps.controlplane.models import ProjectSubscription
account = Account.objects.get(pk=os.environ["REVIEWED_FIXTURE_ACCOUNT"])
before = ProjectSubscription.objects.get(project__account=account, project__slug="before")
assert before.plan_code == "free"
before.plan_code = "free-compat"
before.save(update_fields=["plan_code"])
assert ProjectSubscription.objects.get(pk=before.pk).plan_code == "free-compat"
after = Project.objects.create(account=account, name="After", slug="after")
assert ProjectSubscription.objects.create(project=after, provider="manual", plan_code="free").pk
with connection.cursor() as c:
    c.execute("SELECT value FROM controlplane_reviewedforwardfixture")
    assert c.fetchall() == [(1,)]
try:
    with transaction.atomic(), connection.cursor() as c:
        c.execute("INSERT INTO controlplane_reviewedforwardfixture(value) VALUES(-1)")
except IntegrityError:
    pass
else:
    raise AssertionError("Reviewed CHECK constraint was not enforced")
account.delete()
print("PASS: exact reviewed forward manifest, source and apply fingerprint; old ORM writes before/after, new CHECK and reviewed seed")
'
