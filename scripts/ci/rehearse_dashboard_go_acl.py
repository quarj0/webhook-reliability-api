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

    # Independent exact Go V3 profile. The source schema above was expanded
    # without changing the current Go catalog. No real live permission is
    # inferred from this explicitly disposable database.
    from scripts.ops.production_go_forward_manifest import COMMAND_PATH, digest, source_bytes

    def api_query():
        with psycopg.connect(
            host="127.0.0.1", port=55432, dbname="hookstride_dashboard_go",
            user="hookstride_prod_go_api", password="fixture-only-dashboard-v3-api",
            sslmode="disable",
        ) as api, api.cursor() as cursor:
            cursor.execute("SELECT current_database(),session_user,current_user")
            assert cursor.fetchone() == (
                "hookstride_dashboard_go", "hookstride_prod_go_api", "hookstride_prod_go_api",
            )
            cursor.execute("""SELECT hookstride_data.api_contract_ready(),
                hookstride_data.api_contract_ready_v2(),
                to_regprocedure('hookstride_data.api_contract_ready_v3()') IS NOT NULL""")
            old_ready, timing_ready, v3_exists = cursor.fetchone()
            v3_ready = False
            if v3_exists:
                cursor.execute("SELECT hookstride_data.api_contract_ready_v3()")
                v3_ready = cursor.fetchone()[0]
            try:
                with api.transaction():
                    cursor.execute("SELECT count(*) FROM public.webhooks_account")
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise RuntimeError("Restricted API acquired direct Django data access")
            return old_ready, timing_ready, v3_ready

    with (
        psycopg.connect(os.environ["DASHBOARD_SCHEMA_ADMIN_DSN"], autocommit=True) as admin,
        admin.cursor() as cursor,
    ):
        assert cursor.execute("SELECT current_database(),session_user").fetchone() == (
            "hookstride_dashboard_go", "ci",
        )
        cursor.execute(
            "ALTER ROLE hookstride_prod_go_api PASSWORD 'fixture-only-dashboard-v3-api'",
        )
    assert api_query() == (True, False, False)
    timing = (
        "hookstride_data.api_event_details_v2(bytea,uuid[]),"
        "hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,"
        "timestamptz,timestamptz,bigint,bigint,boolean,text,text)"
    )
    with connection.cursor() as cursor:
        cursor.execute("GRANT EXECUTE ON FUNCTION " + timing + " TO hookstride_prod_go_api")
    assert api_query() == (True, True, False)
    with connection.cursor() as cursor:
        cursor.execute("REVOKE EXECUTE ON FUNCTION " + timing + " FROM hookstride_prod_go_api")
    assert api_query() == (True, False, False) and go_catalog() == before

    files = list(go.DASHBOARD_FILES)
    statements = [source_bytes(Path.cwd(), entry) for entry in files]
    with transaction.atomic(), connection.cursor() as cursor:
        sid = transaction.savepoint()
        for statement in statements:
            cursor.execute(statement)
        go.verify_legacy_inventory(cursor, go.LEGACY | go.DASHBOARD_API)
        post = go.catalog_digest(cursor)
        transaction.savepoint_rollback(sid)
        assert go.catalog_digest(cursor) == before
    contract = go.profile_contract(go.DASHBOARD_PROFILE)
    command = Path(COMMAND_PATH).read_bytes()
    command_entry = {
        "path": COMMAND_PATH,
        "blob_sha": hashlib.sha1(
            b"blob " + str(len(command)).encode() + bytes([0]) + command, usedforsecurity=False,
        ).hexdigest(),
        "source_sha256": hashlib.sha256(command).hexdigest(),
    }
    go_manifest = go.validate_profile({
        "schema_version": 2, "profile": go.DASHBOARD_PROFILE,
        "role_profile": contract["role_profile"], "runtime_roles": contract["runtime_roles"],
        "api_before": contract["api_before"], "api_after": contract["api_after"],
        "semantic_contract_sha256": digest(contract), "files": files,
        "candidate_command": command_entry,
        "old_revision": "43c3416890c01cb631b34c3351e6a2b429f87fd6",
        "candidate_revision": os.environ["GITHUB_SHA"],
        "database": "hookstride_dashboard_go", "target_id": target,
        "pre_catalog_sha256": before, "post_catalog_sha256": post,
        "compatibility_proof_sha256": hashlib.sha256(b"isolated candidate proof only").hexdigest(),
    })
    source_bytes(Path.cwd(), command_entry, command=True)
    with transaction.atomic(), connection.cursor() as cursor:
        assert go.inspect(cursor, go_manifest)["state"] == "pending"
        for rejected in (
            {**go_manifest, "api_after": go_manifest["api_after"][:-1]},
            {**go_manifest, "files": list(reversed(files))},
        ):
            try:
                go.validate_profile(rejected)
            except ValueError:
                pass
            else:
                raise RuntimeError("Partial or reordered exact V3 profile accepted")
        try:
            with transaction.atomic():
                go.apply_exact(cursor, {**go_manifest, "post_catalog_sha256": "d" * 64},
                               statements)
        except ValueError:
            pass
        else:
            raise RuntimeError("Wrong V3 post-catalog accepted")
        assert go.catalog_digest(cursor) == before
        assert go.apply_exact(cursor, go_manifest, statements)["state"] == "installed"
        assert go.apply_exact(cursor, go_manifest, statements)["state"] == "installed"
    assert api_query() == (True, False, True)
    one = sorted(go.DASHBOARD_API)[0]
    with connection.cursor() as cursor:
        cursor.execute("REVOKE EXECUTE ON FUNCTION " + one + " FROM hookstride_prod_go_api")
    assert api_query() == (False, False, False)
    with connection.cursor() as cursor:
        cursor.execute("GRANT EXECUTE ON FUNCTION " + one + " TO hookstride_prod_go_api")
        cursor.execute("GRANT EXECUTE ON FUNCTION " + timing + " TO hookstride_prod_go_api")
    assert api_query() == (False, False, False)
    with connection.cursor() as cursor:
        cursor.execute("REVOKE EXECUTE ON FUNCTION " + timing + " FROM hookstride_prod_go_api")

    # A NOINHERIT role with SET ROLE authority is still an authority bypass.
    with (
        psycopg.connect(os.environ["DASHBOARD_SCHEMA_ADMIN_DSN"], autocommit=True) as admin,
        admin.cursor() as cursor,
    ):
        for role in ("dashboard_ci_owner", "pg_read_all_data"):
            cursor.execute("GRANT " + role +
                           " TO hookstride_prod_go_api WITH INHERIT FALSE, SET TRUE")
            try:
                assert api_query() == (False, False, False)
            finally:
                cursor.execute("REVOKE " + role + " FROM hookstride_prod_go_api")
        with psycopg.connect(
            host="127.0.0.1", port=55432, dbname="hookstride_dashboard_go",
            user="hookstride_prod_go_api", password="fixture-only-dashboard-v3-api",
            sslmode="disable",
        ) as retained:
            cursor.execute("ALTER ROLE hookstride_prod_go_api VALID UNTIL '2000-01-01 UTC'")
            try:
                assert retained.execute(
                    "SELECT hookstride_data.api_contract_ready_v3()"
                ).fetchone() == (False,)
            finally:
                cursor.execute("ALTER ROLE hookstride_prod_go_api VALID UNTIL 'infinity'")
    for statements, cleanup in (
        (
            ("CREATE FUNCTION public.v3_fixture_extra() RETURNS integer LANGUAGE sql "
             "SECURITY DEFINER SET search_path=pg_catalog AS 'SELECT 1'",),
            "DROP FUNCTION public.v3_fixture_extra()",
        ),
        (
            ("CREATE SEQUENCE public.v3_fixture_sequence",
             "GRANT SELECT ON SEQUENCE public.v3_fixture_sequence TO hookstride_prod_go_api"),
            "DROP SEQUENCE public.v3_fixture_sequence",
        ),
        (
            ("CREATE SCHEMA v3_fixture_extra",
             "GRANT USAGE ON SCHEMA v3_fixture_extra TO hookstride_prod_go_api"),
            "DROP SCHEMA v3_fixture_extra",
        ),
        (
            ("CREATE FUNCTION hookstride_data.v3_fixture_extra() RETURNS integer LANGUAGE sql "
             "SECURITY DEFINER SET search_path=pg_catalog AS 'SELECT 1'",
             "REVOKE ALL ON FUNCTION hookstride_data.v3_fixture_extra() FROM PUBLIC",
             "GRANT EXECUTE ON FUNCTION hookstride_data.v3_fixture_extra() "
             "TO hookstride_prod_go_api"),
            "DROP FUNCTION hookstride_data.v3_fixture_extra()",
        ),
    ):
        with connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
        try:
            assert api_query() == (False, False, False)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(cleanup)

    assert api_query() == (True, False, True)
    with transaction.atomic(), connection.cursor() as cursor:
        assert go.inspect(cursor, go_manifest)["state"] == "installed"
    print("REVIEWED_RESTRICTED_DASHBOARD_V3_FIXTURE=" + canonical({
        "candidate_revision": go_manifest["candidate_revision"],
        "fixture_only_pre_catalog_sha256": before,
        "fixture_only_post_catalog_sha256": post,
        "semantic_contract_sha256": digest(contract),
        "candidate_command": command_entry,
        "exact_old_timing_full_partial_mixed_profiles_verified": True,
    }))



run()
