"""Disposable PG18.7 same-database Go ACL proof around the 48-node forward expansion."""

import hashlib
import inspect
import json
import os
import subprocess
from io import StringIO
from pathlib import Path

import psycopg
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

from apps.controlplane.management.commands import production_expand_go_schema as go
from scripts.ops.production_forward_manifest import canonical


def run():
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    assert connection.settings_dict["NAME"] == "hookstride_dashboard_go"
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert str(connection.settings_dict["PORT"]) == "55432"
    connection.ensure_connection()
    assert connection.pg_version == 180007 and not MigrationRecorder(connection).has_table()
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user,rolsuper FROM pg_roles WHERE rolname=current_user")
        assert cursor.fetchone() == ("dashboard_ci_owner", False)
    executor = MigrationExecutor(connection)
    leafs = executor.loader.graph.leaf_nodes()
    # Exact current main migration heads, not Django's latest models.
    old_targets = [
        leaf for leaf in leafs if leaf[0] not in {
            "controlplane", "security", "billing", "webhooks", "ingress",
            "alerts", "support", "destinations",
        }
    ] + [
        ("controlplane", "0013_account_email_change"),
        ("billing", "0005_free_go_allocation"),
        ("webhooks", "0027_join_legacy_defaults_and_scoped_keys"),
        ("ingress", "0020_join_source_defaults_and_legacy_histories"),
        ("alerts", "0016_reconcile_production_email_counter"),
        ("support", "0012_support_guest_access"),
    ]
    executor.migrate(old_targets)
    from apps.controlplane.management.commands import production_expand_schema as django_expand
    with connection.cursor() as cursor:
        for table in django_expand.REVIEWED_LEGACY_RLS:
            cursor.execute(f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY')
    subprocess.run(
        [os.environ["DASHBOARD_SCHEMA_GO_BINARY"], "init-schema"],
        env={**os.environ, "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": os.environ["DATABASE_URL"]},
        check=True,
    )
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
        target = str(cursor.fetchone()[0])
    with (
        psycopg.connect(os.environ["DASHBOARD_SCHEMA_ADMIN_DSN"], autocommit=True) as admin,
        admin.cursor() as cursor,
    ):
        rendered = subprocess.check_output([
            "sh", "deploy/go-production/render-fleet-bootstrap.sh",
            "hookstride_dashboard_go", target, "--create-roles",
        ], text=True)
        assert rendered.startswith("\\set ON_ERROR_STOP on\n")
        cursor.execute(rendered.split("\n", 1)[1])
    with connection.cursor() as cursor:
        rendered = subprocess.check_output([
            "sh", "deploy/go-production/render-fleet-bootstrap.sh",
            "hookstride_dashboard_go", target, "--precreated-roles",
        ], text=True)
        assert rendered.startswith("\\set ON_ERROR_STOP on\n")
        cursor.execute(rendered.split("\n", 1)[1])
        for path in (
            "dataplane/production_timing_history_v2_draft.sql",
            "dataplane/production_delivery_security_posture_draft.sql",
        ):
            cursor.execute(Path(path).read_text())

    def go_catalog():
        with transaction.atomic(), connection.cursor() as cursor:
            go.verify_legacy_inventory(cursor)
            return go.catalog_digest(cursor)

    before = go_catalog()
    entries = []
    for migration, backwards in MigrationExecutor(connection).migration_plan(leafs):
        assert not backwards
        source = Path(inspect.getfile(type(migration))).read_bytes()
        entries.append({
            "app": migration.app_label, "name": migration.name,
            "blob_sha": hashlib.sha1(
                b"blob " + str(len(source)).encode() + b"\0" + source, usedforsecurity=False,
            ).hexdigest(),
            "source_sha256": hashlib.sha256(source).hexdigest(),
            "operations": [type(operation).__name__ for operation in migration.operations],
        })
    assert len(entries) == 48
    manifest = {
        "schema_version": 1,
        "old_revision": "43c3416890c01cb631b34c3351e6a2b429f87fd6",
        "candidate_revision": os.environ["GITHUB_SHA"],
        "database": "hookstride_dashboard_go",
        "compatibility_proof_sha256": hashlib.sha256(b"synthetic same-db fixture only").hexdigest(),
        "migrations": entries,
    }
    def report(approval=None):
        out = StringIO()
        kwargs = {"expected_database": manifest["database"],
                  "reviewed_forward_manifest": canonical(manifest), "stdout": out, "no_color": True}
        if approval is not None:
            kwargs["apply_plan"] = approval
        call_command("production_expand_schema", **kwargs)
        return json.loads(out.getvalue())

    plan = report()
    assert len(plan["migrations"]) == 48
    assert go_catalog() == before
    assert report(plan["plan_sha256"])["migrations"] == plan["migrations"]
    assert report()["migrations"] == []
    assert go_catalog() == before
    print("REVIEWED_DORMANT_DASHBOARD_GO_FIXTURE=" + canonical({
        "candidate_revision": manifest["candidate_revision"],
        "fixture_only_go_pre_catalog_sha256": before,
        "fixture_only_go_post_catalog_sha256": go_catalog(),
        "same_db_non_superuser_owner": True,
    }))
    print("PASS actual same-DB non-superuser owner, restricted Go ACL catalog unchanged")


run()
