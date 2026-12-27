"""Disposable hosted proof against the actual current Django/Go schema."""

import hashlib
import os
from uuid import UUID, uuid4

import psycopg
from django.db import connection, transaction
from psycopg.conninfo import conninfo_to_dict

from apps.operator_dashboard.fleet_aggregate import OPS_READER_FUNCTION_SHA256, read_go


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
    print("PASS actual current full Django/Go schema restricted Ops reader")


run()
