"""Combined exact old-runtime Django/Go forward history, disposable CI only."""
import hashlib
import inspect
import json
import os
import sys
from datetime import date
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from psycopg import sql

from apps.ingress.models import IncomingSource
from apps.webhooks.models import Account, APIKey, Endpoint, Project, UsageMonthly
from scripts.ci.rehearse_reviewed_go_forward import run as rehearse_go
from scripts.ops.production_forward_manifest import canonical, validate

OLD = "bbb59396beee553357ea8e169c853a1adf58c666"
PINS = {
    "apps/ingress/migrations/0011_dormant_testing_commissioning.py": (
        "36583bc94379408ecac2d375b25c0a6e98954a7c"
    ),
    "apps/ingress/migrations/0012_dev_native_source_preview_choices.py": (
        "cc5506729a5014cb1150c177085f07902b38deb7"
    ),
    "apps/ingress/migrations/0012_legacy_overlap_defaults.py": (
        "5d9832ba0aa9af081f784e7392bb7b7e77d23974"
    ),
    "apps/ingress/migrations/0013_standard_webhooks_source.py": (
        "42ba01dc91b355ac455e2f717ffe4871e50f8124"
    ),
    "apps/ingress/migrations/0014_testing_simulation_receipt.py": (
        "659361a544b0f4c1176f17571d30caccd8cf02ff"
    ),
    "apps/ingress/migrations/0015_workspace_testing_projects_and_simulations.py": (
        "8997e148af0d85ea347ec4b256a064ef111395dd"
    ),
    "apps/ingress/migrations/0016_testing_workspace_resources.py": (
        "5b884b94b01715f04f87ba4eb80234dd57e5e69f"
    ),
    "apps/ingress/migrations/0017_testing_metadata_recovery.py": (
        "21a4ccde7bc20f785d161964a176e7de7fd1cd39"
    ),
    "apps/ingress/migrations/0018_join_testing_and_production_histories.py": (
        "3ee51130537e90ff3e6b6010801db5e5590fe134"
    ),
    "apps/ingress/migrations/0018_source_default_forwarding.py": (
        "6256ab67e9f1fa835413fb8667a86188a19d8ac5"
    ),
    "apps/ingress/migrations/0019_join_legacy_defaults_and_testing_histories.py": (
        "8b31065399ce9b99a49e92f9fc153947d037e71e"
    ),
    "apps/ingress/migrations/0019_testing_source_default_forwarding.py": (
        "1383383c6ff67f9b9e5b8e933c981b2070ae642a"
    ),
    "apps/ingress/migrations/0020_join_source_defaults_and_legacy_histories.py": (
        "5dc0508d79567a3964f1ebd12a977e8d563688c6"
    ),
    "apps/webhooks/migrations/0021_legacy_overlap_defaults.py": (
        "a54747b179be73c587edc38be71d2308be9fd157"
    ),
    "apps/webhooks/migrations/0021_scoped_event_key_issuance.py": (
        "852800cc81f6eedb767feb625e57c6b614bd654c"
    ),
    "apps/webhooks/migrations/0022_endpoint_auto_replay_policy_foundation.py": (
        "b17ac47f756dac0a2561825c5412292a5d539f0b"
    ),
    "apps/webhooks/migrations/0023_endpoint_signing_protocol.py": (
        "04702f0400cee187f62a8340bd84f780ec0b601a"
    ),
    "apps/webhooks/migrations/0024_polling_destination_transport.py": (
        "f0245a87243b9da40f9e8176dca9da7e6b0003f7"
    ),
    "apps/webhooks/migrations/0025_scoped_project_key_issuance.py": (
        "7866c4a62c44d3f57afeec722e4b0924c8b96f8e"
    ),
    "apps/webhooks/migrations/0026_scoped_project_resource_keys.py": (
        "ed31702a36520ebed6dbb2c99677f345b63b456a"
    ),
    "apps/webhooks/migrations/0027_join_legacy_defaults_and_scoped_keys.py": (
        "02919b23b188b882e82fe63afe17253dd27bc4fc"
    ),
}
TESTING_TABLES = (
    "ingress_testingcommissioningbinding",
    "ingress_testingcommissioningintent",
    "ingress_testingcommissioningoutbox",
    "ingress_testingsimulationreceipt",
    "ingress_testingworkspaceproject",
    "ingress_testingworkspacesimulation",
    "ingress_testingworkspaceapikey",
    "ingress_testingworkspacedestination",
    "ingress_testingworkspacesimulationdelivery",
    "ingress_testingworkspacesource",
    "ingress_testingworkspaceroute",
    "ingress_testingworkspacesimulationattempt",
)
RLS = (
    "auth_group",
    "auth_group_permissions",
    "auth_permission",
    "auth_user",
    "auth_user_groups",
    "auth_user_user_permissions",
    "controlplane_accountmembership",
    "controlplane_controltoken",
    "controlplane_externalconsumeridentity",
    "controlplane_projectsubscription",
    "controlplane_subscriptionevent",
    "django_admin_log",
    "django_content_type",
    "django_migrations",
    "django_session",
    "ingress_eventroute",
    "ingress_incomingdelivery",
    "ingress_incomingmessage",
    "ingress_incomingsource",
    "ingress_referencebinding",
    "webhooks_account",
    "webhooks_apikey",
    "webhooks_deliveryattempt",
    "webhooks_endpoint",
    "webhooks_event",
    "webhooks_project",
    "webhooks_usagemonthly",
)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def rls_profile():
    with connection.cursor() as cursor:
        cursor.execute("""SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind='r' AND c.relrowsecurity
            ORDER BY c.relname COLLATE "C" """)
        rows = cursor.fetchall()
        cursor.execute("""SELECT count(*) FROM pg_policy p
            JOIN pg_class c ON c.oid=p.polrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'""")
        require(cursor.fetchone() == (0,), "Unexpected old RLS policy")
    return rows


def old_rows(label):
    account = Account.objects.create(name=label, slug=label)
    project = Project.objects.create(account=account, name=label, slug=label)
    endpoint = Endpoint.objects.create(project=project, name=label,
                                       url="https://example.com/receiver")
    key, raw = APIKey.issue(project=project, name=label)
    require(key.matches(raw) and key.scopes is None, "Legacy key contract changed")
    source = IncomingSource.objects.create(project=project, name=label, provider="custom",
                                            routing="rules", signing_secret="fixture-only")
    usage = UsageMonthly.objects.create(project=project, period_start=date(2026,1,1),
                                        events_ingested=7, go_events_ingested=3)
    return project, endpoint, key, source, usage


def run():
    require(os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.getenv("GITHUB_ACTIONS") == "true", "Disposable hosted fixture only")
    protocol_proof = os.getenv("HOST_TESTING_PLAN_PROTOCOL_PROOF") == "1"
    fixture_database = "hookstride" if protocol_proof else "hookstride_production_fixture"
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(),session_user")
        require(cursor.fetchone() == (fixture_database, "ci"),
                "Unexpected disposable fixture database")
        cursor.execute("""SELECT count(*) FROM pg_default_acl d
            CROSS JOIN LATERAL aclexplode(d.defaclacl) a
            WHERE d.defaclrole=current_user::regrole::oid AND d.defaclobjtype='r'
              AND d.defaclnamespace IN (0,'public'::regnamespace::oid)
              AND a.grantee<>current_user::regrole::oid""")
        require(cursor.fetchone()==(0,), "Fixture has unreviewed table default grants")
        for table in RLS:
            cursor.execute(sql.SQL("ALTER TABLE public.{} ENABLE ROW LEVEL SECURITY").format(
                sql.Identifier(table)))
    expected = [(table, True, False) for table in sorted(RLS)]
    require(rls_profile() == expected, "Old RLS profile not retained")
    before = old_rows("old-runtime-before")
    source = Path(os.environ["NONBILLING_CANDIDATE"])
    for path, expected_blob in PINS.items():
        origin, destination = source / path, Path(path)
        require(origin.is_file() and not origin.is_symlink() and not destination.exists(),
                "Historical source rewritten or missing")
        raw = origin.read_bytes()
        actual_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw,
                                  usedforsecurity=False).hexdigest()
        require(actual_blob == expected_blob, "Immutable migration source mismatch")
        destination.write_bytes(raw)
    executor = MigrationExecutor(connection)
    entries = []
    for migration, reverse in executor.migration_plan(executor.loader.graph.leaf_nodes()):
        filename = Path(inspect.getsourcefile(type(migration)))
        path = filename.relative_to(Path.cwd()).as_posix()
        require(not reverse and migration.atomic and path in PINS, "Unexpected migration plan")
        entries.append({"app": migration.app_label, "name": migration.name,
                        "blob_sha": PINS[path],
                        "source_sha256": hashlib.sha256(filename.read_bytes()).hexdigest(),
                        "operations": [type(op).__name__ for op in migration.operations]})
    require(len(entries) == len(PINS) and {f"apps/{item['app']}/migrations/{item['name']}.py"
                                          for item in entries} == set(PINS),
            "Exact combined 21-node plan missing")
    manifest = validate({
        "schema_version": 1, "old_revision": OLD,
        "candidate_revision": ("69795aba4a685462885b9fd600a953e993ca7c23"
                               if protocol_proof else "b" * 40),
        "database": fixture_database,
        "compatibility_proof_sha256": (
            "47476c6b9625d8f9cf7709c07d93675b614ca6c0275f2d8011114478b672e08c"
            if protocol_proof else hashlib.sha256(b"disposable integration only").hexdigest()
        ),
        "migrations": entries,
    })
    if protocol_proof:
        sys.path.insert(0, str(Path.cwd() / "scripts/ops"))
        from production_deploy_private import _expansion_report

        from scripts.ops.production_forward_manifest import manifest_digest
        require(manifest_digest(manifest)==
                "a531dfd013d98058478441ecbc81dc2e86230dd9db128fc45b49a52cab5e63eb",
                "Approved exact manifest differs")
        def verify_host_report(report, applied, *, reviewed=manifest, accepted=True):
            try:
                verified = _expansion_report(
                    canonical(report).encode(), fixture_database,
                    applied=applied, reviewed_manifest=reviewed,
                )
            except ValueError:
                require(not accepted, "Patched installed host refused exact candidate report")
            else:
                require(accepted and verified==report, "Host accepted unauthorized report")

    def execute(**kwargs):
        out = StringIO()
        call_command("production_expand_schema", expected_database=manifest["database"],
                     reviewed_forward_manifest=canonical(manifest), stdout=out, **kwargs)
        return json.loads(out.getvalue())
    without_backup = execute()
    if protocol_proof:
        verify_host_report(without_backup, False, accepted=False)
    with connection.cursor() as cursor:
        cursor.execute("CREATE ROLE hookstride_backup LOGIN NOINHERIT BYPASSRLS")
        cursor.execute("CREATE ROLE hookstride_ci_default_negative NOLOGIN")
        cursor.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                       "GRANT SELECT ON TABLES TO hookstride_backup")
        cursor.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                       "GRANT SELECT ON TABLES TO hookstride_ci_default_negative")
    try:
        execute()
    except CommandError:
        pass
    else:
        raise RuntimeError("Unreviewed extra Testing default grant accepted")
    with connection.cursor() as cursor:
        cursor.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                       "REVOKE SELECT ON TABLES FROM hookstride_ci_default_negative")
        cursor.execute("GRANT pg_read_all_data TO hookstride_ci_default_negative "
                       "WITH INHERIT FALSE, SET TRUE")
        cursor.execute("SELECT pg_has_role('hookstride_ci_default_negative',"
                       "'pg_read_all_data','USAGE'),"
                       "pg_has_role('hookstride_ci_default_negative','pg_read_all_data','MEMBER')")
        require(cursor.fetchone()==(False,True), "Fixture lacks non-inherited role membership")
    try:
        execute()
    except CommandError:
        pass
    else:
        raise RuntimeError("Untrusted SET ROLE path to broad data authority accepted")
    with connection.cursor() as cursor:
        cursor.execute("REVOKE pg_read_all_data FROM hookstride_ci_default_negative")
        cursor.execute("DROP ROLE hookstride_ci_default_negative")
    with connection.cursor() as cursor:
        cursor.execute("GRANT UPDATE ON public.webhooks_project TO hookstride_backup")
    try:
        execute()
    except CommandError:
        pass
    else:
        raise RuntimeError("Backup role with direct write authority accepted")
    with connection.cursor() as cursor:
        cursor.execute("REVOKE UPDATE ON public.webhooks_project FROM hookstride_backup")
        cursor.execute("CREATE SEQUENCE public.hookstride_ci_backup_seq")
        cursor.execute("GRANT USAGE ON SEQUENCE public.hookstride_ci_backup_seq "
                       "TO hookstride_backup")
    try:
        execute()
    except CommandError:
        pass
    else:
        raise RuntimeError("Backup role with mutable sequence authority accepted")
    with connection.cursor() as cursor:
        cursor.execute("REVOKE USAGE ON SEQUENCE public.hookstride_ci_backup_seq "
                       "FROM hookstride_backup")
        cursor.execute("DROP SEQUENCE public.hookstride_ci_backup_seq")
    try:
        execute(apply_plan=without_backup["plan_sha256"])
    except CommandError:
        pass
    else:
        raise RuntimeError("Stale plan accepted changed backup default grant")
    first = execute()
    require(first["plan_sha256"] != without_backup["plan_sha256"],
            "Backup default authority omitted from plan fingerprint")
    require(len(first["migrations"]) == 21 and not first["applied"], "Not exact inspect plan")
    if protocol_proof:
        verify_host_report(first, False)
        verify_host_report({**first, "plan_sha256": "0"*64}, False, accepted=False)
        verify_host_report(first, False, reviewed={**manifest,"candidate_revision":"e"*40},
                           accepted=False)
    applied = execute(apply_plan=first["plan_sha256"])
    if protocol_proof:
        verify_host_report(applied, True)
    require(applied["migrations"] == first["migrations"] and applied["applied"],
            "Combined exact forward plan not applied")
    final = execute()
    require(final["migrations"] == [], "Pending reviewed migrations remain")
    if protocol_proof:
        verify_host_report(final, False)

    require(rls_profile() == expected, "Forward schema changed existing RLS flags")
    for obj in before:
        obj.refresh_from_db()
    require(before[2].scopes is None and before[4].events_ingested == 7
            and before[4].go_events_ingested == 3, "Old rows changed")
    after = old_rows("old-runtime-after")
    require(after[2].scopes is None and not after[3].go_managed,
            "Old writer inferred a new capability")
    # Actual RLS: even with explicit SELECT, a nonowner, non-bypass role sees no
    # existing owner project rows. Never grant such access in production.
    with connection.cursor() as cursor:
        cursor.execute("CREATE ROLE hookstride_ci_rls_reader NOSUPERUSER NOBYPASSRLS NOLOGIN")
        cursor.execute("GRANT USAGE ON SCHEMA public TO hookstride_ci_rls_reader")
        cursor.execute("GRANT SELECT ON public.webhooks_project TO hookstride_ci_rls_reader")
        cursor.execute("""SELECT c.relname,
            NOT EXISTS(SELECT FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                       WHERE a.grantee<>c.relowner AND NOT (
                           a.grantee=to_regrole('hookstride_backup')::oid AND
                           a.privilege_type='SELECT' AND NOT a.is_grantable
                           AND a.grantor=c.relowner))
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind='r' AND c.relname=ANY(%s)
            ORDER BY c.relname""", [list(TESTING_TABLES)])
        require(cursor.fetchall()==[(table,True) for table in sorted(TESTING_TABLES)],
                "New dormant Testing table ACL exceeds exact backup read-only exception")
        cursor.execute("""SELECT count(*) FROM pg_roles r CROSS JOIN pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE r.rolname IN ('hookstride_ci_rls_reader','hookstride_prod_go_api',
              'hookstride_prod_go_worker','hookstride_prod_go_publisher','hookstride_prod_go_legacy')
              AND n.nspname='public' AND c.relname=ANY(%s)
              AND (has_table_privilege(r.oid,c.oid,
                  'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))""",
            [list(TESTING_TABLES)])
        require(cursor.fetchone()==(0,), "Dormant Testing exposed to untrusted runtime role")
        # The existing backup authority can read the new tables, but cannot
        # write or widen access. Ordinary application/runtime roles cannot read.
        cursor.execute("SET SESSION AUTHORIZATION hookstride_backup")
        for table in TESTING_TABLES:
            cursor.execute(sql.SQL("SELECT count(*) FROM public.{}").format(
                sql.Identifier(table)))
            require(cursor.fetchone() == (0,), "Backup could not read dormant table")
            try:
                cursor.execute(sql.SQL("DELETE FROM public.{} WHERE false").format(
                    sql.Identifier(table)))
            except DatabaseError as exc:
                require(getattr(exc.__cause__, "sqlstate", None)=="42501",
                        "Unexpected backup write refusal")
            else:
                raise RuntimeError("Backup can write a dormant Testing table")
        cursor.execute("RESET SESSION AUTHORIZATION")
        cursor.execute(sql.SQL("GRANT SELECT ON public.{} TO hookstride_ci_rls_reader").format(
            sql.Identifier(TESTING_TABLES[0])))
        try:
            execute()
        except CommandError:
            pass
        else:
            raise RuntimeError("Unreviewed post-catalog Testing ACL accepted")
        cursor.execute(sql.SQL("REVOKE SELECT ON public.{} FROM hookstride_ci_rls_reader").format(
            sql.Identifier(TESTING_TABLES[0])))
        cursor.execute("SET SESSION AUTHORIZATION hookstride_ci_rls_reader")
        cursor.execute("SELECT count(*) FROM public.webhooks_project")
        require(cursor.fetchone() == (0,), "Explicit SELECT bypassed RLS")
        for table in TESTING_TABLES:
            try:
                cursor.execute(sql.SQL("SELECT count(*) FROM public.{}").format(
                    sql.Identifier(table)))
            except DatabaseError as exc:
                require(getattr(exc.__cause__, "sqlstate", None)=="42501",
                        "Unexpected Testing ACL failure")
            else:
                raise RuntimeError("Distinct nonowner can read dormant Testing table")
        cursor.execute("RESET SESSION AUTHORIZATION")
        cursor.execute("REVOKE SELECT ON public.webhooks_project FROM hookstride_ci_rls_reader")
        cursor.execute("REVOKE USAGE ON SCHEMA public FROM hookstride_ci_rls_reader")
        cursor.execute("DROP ROLE hookstride_ci_rls_reader")
    # Go proof uses exact schema-only profile on the same disposable database
    # after BOTH Django histories are applied; real restricted legacy role
    # readiness and old worker behavior proven, no new wrappers granted.
    if protocol_proof:
        print("PASS exact approved Testing plan host report inspection, apply and empty check; "
              "false backup, arbitrary and other candidate refused")
    rehearse_go()
    print("DJANGO_FORWARD_ISOLATED_ORDER " + json.dumps(entries, sort_keys=True,
                                                       separators=(",", ":")))
    print("PASS exact backup SELECT only, stale plan and unexpected default/post ACL refused")
    print("PASS both exact 21 Django nodes, real retained RLS, old writes and same DB Go profile")
