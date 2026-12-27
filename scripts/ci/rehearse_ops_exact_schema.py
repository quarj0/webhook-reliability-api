"""Disposable hosted proof against the actual current Django/Go schema."""

import hashlib
import os
from uuid import UUID, uuid4

import psycopg
from django.db import connection, transaction
from psycopg.conninfo import conninfo_to_dict

from apps.operator_dashboard.fleet_aggregate import read_go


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
            "'hookstride_data.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure"
        )
        definition, definer, config, owned = cursor.fetchone()
        assert definer is True and config == ["search_path=pg_catalog"] and owned is True
        print("Ops exact function definition SHA256:", hashlib.sha256(definition.encode()).hexdigest())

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
            ("SELECT hookstride_data.ops_fleet_aggregate_v2(%s,1,ARRAY[]::uuid[])", (uuid4(),)),
        ):
            try:
                reader.execute(query, args)
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Actual schema unexpectedly allows out-of-scope reader access")
    print("PASS actual current full Django/Go schema restricted Ops reader")


run()
