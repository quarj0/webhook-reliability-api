"""Disposable hosted proof against the actual current Django/Go schema."""

import hashlib
import inspect
import os
import sys
from io import StringIO
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from apps.controlplane.management.commands import production_expand_schema as auth_schema
from apps.operator_dashboard.fleet_aggregate import OPS_READER_FUNCTION_SHA256, read_go
from scripts.ops.production_forward_manifest import canonical

# Exact old-applied graph and ordered reviewed auth nodes from the actual
# dedicated main/DEV history rehearsal. No candidate-derived broad permit.
AUTH_NODES = (
    ("billing", "0006_workspaceenterprisecontract"),
    ("controlplane", "0014_controltoken_login_method"),
    ("controlplane", "0015_saml_login_method"),
    ("controlplane", "0016_user_public_identity"),
    ("controlplane", "0017_projectsubscription_security_entitlement_epoch"),
    ("controlplane", "0014_legacy_overlap_defaults"),
    ("controlplane", "0017_join_legacy_defaults_and_login_histories"),
    ("controlplane", "0020_join_dormant_auth_paid_security"),
    ("controlplane", "0022_order_legacy_auth_paid"),
    ("controlplane", "0018_clidevicegrant"),
    ("controlplane", "0019_cli_device_revocation_fence"),
    ("controlplane", "0021_clidevice_legacy_writer_default"),
    ("controlplane", "0023_join_auth_paid_and_cli_histories"),
    ("security", "0001_workspace_saml_configuration"),
    ("security", "0002_saml_admission_state"),
    ("security", "0003_saml_member_revocation_fence"),
    ("security", "0004_backup_passkey_recovery"),
    ("security", "0005_workspacesamldomain"),
    ("security", "0006_workspacesamlconfiguration_enterprise_contract"),
    ("security", "0007_workspacesamlconfiguration_paid_team_authority"),
    ("security", "0007_saml_membership_revocation_search_path"),
    ("security", "0008_join_paid_saml_and_revocation_histories"),
)
AUTH_ENTRIES_SHA256 = "f6e70b23d7477889092d40ef9d5f7ebe45a9419bbaf2a5669135c2e133f4ac46"


def require_denied(database, query):
    try:
        database.execute(query)
    except psycopg.errors.InsufficientPrivilege:
        return
    raise AssertionError("Unexpected cross-role access in combined schema")


def verify_combined_auth_post():
    # Only the dedicated disposable branch enters this path after a fresh
    # exact schema and the real isolated backup default role were installed.
    assert os.environ.get("GITHUB_REF") == "refs/heads/review/main-auth-ops-commissioning-20261227"
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(),current_user,session_user,pg_is_in_recovery()"
        )
        assert cursor.fetchone() == ("ops_exact", "ops_exact_owner", "ops_exact_owner", False)
        for table in auth_schema.REVIEWED_LEGACY_RLS:
            cursor.execute(sql.SQL("ALTER TABLE public.{} ENABLE ROW LEVEL SECURITY").format(
                sql.Identifier(table),
            ))

    executor = MigrationExecutor(connection)
    applied = executor.loader.applied_migrations
    assert set(applied) == set(executor.loader.graph.nodes) and len(applied) == 146
    try:
        # Compute actual exact old graph's pending plan without changing any
        # migration records or executing DDL a second time.
        executor.loader.applied_migrations = {
            key: value for key, value in applied.items() if key not in AUTH_NODES
        }
        assert len(executor.loader.applied_migrations) == 124
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
    finally:
        executor.loader.applied_migrations = applied
    assert [(m.app_label, m.name) for m, back in pending if not back] == list(AUTH_NODES)
    assert len(pending) == len(AUTH_NODES) and not any(back for _, back in pending)
    entries = []
    for migration, _ in pending:
        source = Path(inspect.getfile(type(migration))).read_bytes()
        entries.append({
            "app": migration.app_label, "name": migration.name,
            "blob_sha": hashlib.sha1(
                b"blob " + str(len(source)).encode() + b"\0" + source, usedforsecurity=False,
            ).hexdigest(),
            "source_sha256": hashlib.sha256(source).hexdigest(),
            "operations": [type(operation).__name__ for operation in migration.operations],
        })
    assert hashlib.sha256(canonical(entries).encode()).hexdigest() == AUTH_ENTRIES_SHA256
    manifest = {
        "schema_version": 1, "old_revision": "ba046b6cd99fdf0f346d0474671cb80cff8cbadd",
        "candidate_revision": os.environ["GITHUB_SHA"], "database": "ops_exact",
        "compatibility_proof_sha256": hashlib.sha256(b"disposable combined fixture").hexdigest(),
        "migrations": entries,
    }
    out = StringIO()
    call_command(
        "production_expand_schema", expected_database="ops_exact",
        reviewed_forward_manifest=canonical(manifest), stdout=out, no_color=True,
    )
    sys.path.insert(0, str(Path("scripts/ops").resolve()))
    from production_deploy_private import _expansion_report
    report = _expansion_report(
        out.getvalue(), "ops_exact", applied=False, reviewed_manifest=manifest,
    )
    assert report["migrations"] == []

    backup_dsn = os.environ["HOOKSTRIDE_OPS_AUTH_BACKUP_DSN"]
    opts = conninfo_to_dict(backup_dsn)
    assert opts["host"] == "127.0.0.1" and opts["dbname"] == "ops_exact"
    assert opts["user"] == "hookstride_backup" and opts["sslmode"] == "verify-full"
    assert opts["channel_binding"] == "require"
    with psycopg.connect(backup_dsn, autocommit=True) as backup:
        assert backup.execute(
            "SELECT session_user,current_user,current_database(),ssl "
            "FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()"
        ).fetchone() == ("hookstride_backup", "hookstride_backup", "ops_exact", True)
        for table in auth_schema.AUTH_TABLES:
            assert backup.execute(sql.SQL("SELECT count(*) FROM public.{}").format(
                sql.Identifier(table),
            )).fetchone()[0] >= 0
            require_denied(backup, sql.SQL("DELETE FROM public.{} WHERE false").format(
                sql.Identifier(table),
            ))
        for table in auth_schema.AUTH_IDENTITY_TABLES:
            sequence = table + "_id_seq"
            assert backup.execute(sql.SQL("SELECT last_value FROM public.{}").format(
                sql.Identifier(sequence),
            )).fetchone() is not None
            require_denied(backup, sql.SQL("SELECT nextval({})").format(
                sql.Literal("public." + sequence),
            ))
        require_denied(backup, "SELECT count(*) FROM hookstride_data.events")
        require_denied(
            backup, "SELECT hookstride_ops.ops_fleet_aggregate_v2(NULL::uuid,1,ARRAY[]::uuid[])",
        )


def run():
    assert os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    assert connection.vendor == "postgresql" and connection.pg_version == 180007
    assert connection.settings_dict["NAME"] == "ops_exact"
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    dsn = os.environ["HOOKSTRIDE_OPS_GO_FLEET_READ_DSN"]
    target = UUID(os.environ["HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID"])
    opts = conninfo_to_dict(dsn)
    assert opts["host"] == "127.0.0.1" and opts["dbname"] == "ops_exact"
    assert opts["user"] == "hookstride_ops_fleet_reader" and opts["sslmode"] == "verify-full"
    assert opts["channel_binding"] == "require" and target.int
    auth_composition = os.getenv("HOOKSTRIDE_OPS_AUTH_COMPOSITION_PROOF") == "1"
    if auth_composition:
        verify_combined_auth_post()

    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL search_path=pg_catalog")
        cursor.execute(
            "SELECT pg_get_functiondef(p.oid),p.prosecdef,p.proconfig,"
            "p.proowner=current_user::regrole::oid "
            "FROM pg_proc p WHERE p.oid="
            "'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure"
        )
        definition, definer, config, owned = cursor.fetchone()
        assert definer is True and config == ["search_path=pg_catalog"] and owned is True
        definition_sha = hashlib.sha256(definition.encode()).hexdigest()
        assert definition_sha == OPS_READER_FUNCTION_SHA256
        print("Ops exact function definition SHA256:", definition_sha)

    # Dispose-only exact privilege diagnostics; print object identities,
    # never customer rows or credentials. A non-empty unexpected inventory
    # must be addressed by a separately exact reviewed grant contract.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT n.nspname,p.proname,pg_get_function_identity_arguments(p.oid),
                p.prosecdef,format_type(p.prorettype,NULL)
            FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname<>'information_schema' AND left(n.nspname,3)<>'pg_'
              AND p.oid<>'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure
              AND (
                  (has_schema_privilege('hookstride_ops_fleet_reader',n.oid,'USAGE')
                   AND (n.nspname IN ('hookstride_data','hookstride_ops') OR p.prosecdef)
                   AND has_function_privilege('hookstride_ops_fleet_reader',p.oid,'EXECUTE'))
                  OR EXISTS(SELECT FROM aclexplode(p.proacl) a
                       WHERE a.grantee='hookstride_ops_fleet_reader'::regrole::oid)
              )
            ORDER BY 1,2,3
        """)
        print("Ops exact unexpected callable inventory:", cursor.fetchall())
        cursor.execute("""
            SELECT n.nspname,c.relname,c.relkind FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname<>'information_schema' AND left(n.nspname,3)<>'pg_'
              AND CASE WHEN c.relkind='S' THEN
                 has_sequence_privilege('hookstride_ops_fleet_reader',c.oid,'USAGE,SELECT,UPDATE')
                 WHEN c.relkind IN ('r','p','v','m','f') THEN
                 (has_table_privilege('hookstride_ops_fleet_reader',c.oid,
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                  OR has_any_column_privilege('hookstride_ops_fleet_reader',c.oid,
                    'SELECT,INSERT,UPDATE,REFERENCES')) ELSE false END
            ORDER BY 1,2
        """)
        print("Ops exact unexpected relation inventory:", cursor.fetchall())
        cursor.execute("""
            SELECT nspname FROM pg_namespace WHERE nspname<>'information_schema'
              AND left(nspname,3)<>'pg_'
              AND has_schema_privilege('hookstride_ops_fleet_reader',oid,
                'CREATE,USAGE WITH GRANT OPTION') ORDER BY 1
        """)
        print("Ops exact unexpected schema inventory:", cursor.fetchall())
        cursor.execute("""
            SELECT has_database_privilege('hookstride_ops_fleet_reader',current_database(),
                        'CREATE,CONNECT WITH GRANT OPTION,TEMPORARY WITH GRANT OPTION'),
                   EXISTS(SELECT FROM pg_auth_members WHERE
                        member='hookstride_ops_fleet_reader'::regrole::oid
                        OR roleid='hookstride_ops_fleet_reader'::regrole::oid)
        """)
        print("Ops exact unexpected database/membership:", cursor.fetchone())
        cursor.execute("""
            SELECT has_schema_privilege('hookstride_ops_fleet_reader','hookstride_data','USAGE'),
                   has_schema_privilege('hookstride_ops_fleet_reader','hookstride_ops','USAGE')
        """)
        assert cursor.fetchone() == (False, True)

    report = read_go(1, ())
    assert report["coverage"] == "active_commissioned_production_projects"
    assert report["projects"] == 0 and report["active_production_outside_coverage"] == 0
    assert report["history"]["accepted"] == 0 and report["queue"]["due"] == 0

    with psycopg.connect(dsn, autocommit=True) as reader:
        assert reader.execute(
            "SELECT session_user,current_user,current_database(),ssl "
            "FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()"
        ).fetchone() == (
            "hookstride_ops_fleet_reader", "hookstride_ops_fleet_reader", "ops_exact", True,
        )
        if auth_composition:
            for table in auth_schema.AUTH_TABLES:
                require_denied(reader, sql.SQL("SELECT count(*) FROM public.{}").format(
                    sql.Identifier(table),
                ))
            for table in auth_schema.AUTH_IDENTITY_TABLES:
                require_denied(reader, sql.SQL("SELECT last_value FROM public.{}").format(
                    sql.Identifier(table + "_id_seq"),
                ))
        for query, args in (
            ("SELECT count(*) FROM public.auth_user", ()),
            ("SELECT count(*) FROM hookstride_data.events", ()),
            ("SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,1,ARRAY[]::uuid[])", (uuid4(),)),
            ("SELECT hookstride_data.accept_single_event(NULL::bytea,NULL::text,NULL::text,"
             "NULL::bytea,NULL::text,NULL::jsonb)", ()),
            ("SELECT hookstride_data.check_delivery_authority_change()", ()),
            ("SELECT hookstride_data.guard_legacy_acceptance_receipt()", ()),
            ("SELECT hookstride_data.guard_polling_item_owner()", ()),
            ("SELECT hookstride_data.key_scope_allowed(ARRAY[]::text[],'synthetic')", ()),
            ("SELECT hookstride_data.notify_delivery_ready()", ()),
            ("SELECT hookstride_data.reserve_workspace_intake()", ()),
        ):
            try:
                reader.execute(query, args)
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Actual schema unexpectedly allows out-of-scope reader access")
    if auth_composition:
        print("PASS combined auth protected post-catalog and exact Ops/backup isolation")
    print("PASS actual current full Django/Go schema restricted Ops reader")


run()
