"""Run only in a new loopback database named hookstride_ops_upgrade_fixture."""

import argparse
import re
import subprocess
from dataclasses import replace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import install_ops_workspace_hold as upgrade
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

DB = "hookstride_ops_upgrade_fixture"
OPS = "ops_fixture_publisher"
ROOT = upgrade.ROOT


def uid(n):
    return UUID(f"71000000-0000-0000-0000-{n:012d}")


def assert_raises(error, function):
    try:
        function()
    except error:
        return
    raise AssertionError(f"Expected {error.__name__}")


def prepare(conn):
    present = conn.execute("SELECT to_regnamespace('hookstride_data')").fetchone()[0]
    if present is not None:
        raise AssertionError("Expected a wholly new, disposable database.")
    for name in ("schema.sql", "delivery_schema.sql", "workspace_budget.sql"):
        conn.execute((ROOT / name).read_text())
    go = (ROOT / "api_history_schema.go").read_text()
    parts = re.findall(r"`([^`]*)`", go)
    assert len(parts) == 4
    for i, name in enumerate(("event_detail.sql", "event_list.sql", "event_stats.sql")):
        parts[i] += (ROOT / name).read_text()
    conn.execute("".join(parts))
    conn.execute("UPDATE hookstride_data.workspace_escrow_authority SET id=%s", (uid(1),))
    conn.execute("""
        CREATE TABLE public.webhooks_project(id uuid primary key);
        CREATE TABLE public.webhooks_account(id uuid primary key);
        CREATE TABLE public.billing_workspacegoallocation(id uuid primary key);
    """)
    renderer = ROOT.parent / "deploy/go-production/render-fleet-bootstrap.sh"
    bootstrap = subprocess.check_output(["sh", str(renderer), DB, str(uid(1))], text=True)
    conn.execute("\n".join(line for line in bootstrap.splitlines() if not line.startswith("\\set")))
    conn.execute(f"CREATE ROLE {OPS} LOGIN NOINHERIT")
    conn.execute("""
        INSERT INTO hookstride_data.compatible_delivery_logins VALUES
        (to_regrole('hookstride_prod_go_worker')::oid)
    """)
    # Use the same existing project/allocations/events fixture as the
    # workspace guard tests, but with actual commissioned R2 roles.
    setup = (ROOT / "ops_workspace_hold_rehearsal.sql").read_text()
    setup = setup.split("UPDATE hookstride_data.workspace_escrow_authority", 1)[1]
    setup = "UPDATE hookstride_data.workspace_escrow_authority" + setup.split(
        "UPDATE hookstride_data.delivery_outbox SET lease_token=gen_random_uuid()", 1,
    )[0]
    setup = setup.replace("'ops_ws_publisher_fixture'", "'hookstride_prod_go_publisher'").replace(
        "'ops_ws_worker_fixture'", "'hookstride_prod_go_worker'",
    ).replace("       4, CASE WHEN", "       1, CASE WHEN")
    conn.execute(setup)


def publication(conn, *, held, version, request, projects=None, deadline=None):
    return conn.execute(
        """SELECT hold_version FROM hookstride_data.workspace_ops_hold_publish_v1(
              %s,%s,%s,%s,7,1,%s,%s,%s,%s,coalesce(%s,clock_timestamp()+interval '10 minutes'))""",
        (uid(1), uid(2), projects or [uid(11), uid(12)], uid(4), uid(5),
         version, held, request, deadline),
    ).fetchone()[0]


def run(dsn, *, prepare_only=False):
    params = conninfo_to_dict(dsn)
    if params.get("host") != "127.0.0.1" or params.get("dbname") != DB:
        raise AssertionError("This script provisions only the dedicated loopback fixture database.")
    with psycopg.connect(dsn, autocommit=True) as owner:
        # The disposable non-TLS fixture can test the internal SQL path,
        # but cannot authenticate as the standalone operator CLI.
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.qualify_cli_transport(owner))
        transport = Mock()
        transport.pgconn.info = [
            Mock(keyword=b"sslmode", val=b"verify-full"),
            Mock(keyword=b"gssencmode", val=b"disable"),
        ]
        transport.pgconn.ssl_in_use = False
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.qualify_cli_transport(transport))
        transport.pgconn.ssl_in_use = True
        transport.pgconn.info[-1].val = b"prefer"
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.qualify_cli_transport(transport))
        prepare(owner)
        pin = upgrade.ApprovedEndpoint(*owner.execute(
            """SELECT system_identifier::text,host(inet_server_addr()),
                      inet_server_port(),to_regrole(%s)::oid
                  FROM pg_catalog.pg_control_system()""",
            (OPS,),
        ).fetchone())
        make_plan = dict(database=DB, target=uid(1), role=OPS, endpoint=pin)
        original_queue = owner.execute(
            "SELECT event_id, scope_project FROM hookstride_data.delivery_outbox ORDER BY event_id"
        ).fetchall()
        plan = upgrade.expand(owner, **make_plan)
        assert plan["installed_catalog_sha256"] is None
        approval = dict(make_plan, approved=plan["plan_sha256"])
        if prepare_only:
            assert upgrade.expand(owner, **approval)["installed_catalog_sha256"]
            print("Disposable versioned Ops publisher fixture is ready.")
            return
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(
            owner, **{**approval, "approved": "wrong"}
        ))
        for wrong_pin in (
            replace(pin, system_id=str(int(pin.system_id) + 1)),
            replace(pin, publisher_oid=pin.publisher_oid + 1),
            replace(pin, server_address="127.0.0.2"),
            replace(pin, server_port=pin.server_port - 1),
        ):
            assert_raises(upgrade.ExpansionRefused, lambda pin=wrong_pin: upgrade.expand(
                owner, **{**approval, "endpoint": pin}
            ))
        replica = Mock()
        replica.fetchone.return_value = (pin.system_id, pin.server_address, pin.server_port, True)
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.endpoint_fingerprint(
            replica, owner, pin,
        ))
        verifier = "hookstride_data.verify_production_publisher(uuid)"
        owner.execute(f"ALTER FUNCTION {verifier} COST 201")
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(owner, **approval))
        owner.execute(f"ALTER FUNCTION {verifier} COST 100")
        with owner.transaction(force_rollback=True):
            assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(owner, **approval))
        owner.execute("SET synchronous_commit=off")

        def check_commit_mode(cursor, *_):
            assert cursor.execute("SHOW synchronous_commit").fetchone() == ("on",)
            raise RuntimeError("injected transaction failure")

        with patch.object(upgrade, "verified", side_effect=check_commit_mode):
            assert_raises(RuntimeError, lambda: upgrade.expand(owner, **approval))
        assert owner.execute("SHOW synchronous_commit").fetchone() == ("off",)
        assert upgrade.expand(owner, **make_plan) == plan

        for access in ("SELECT ON TABLES", "EXECUTE ON FUNCTIONS"):
            owner.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                f"GRANT {access} TO hookstride_prod_go_legacy"
            )
            assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(owner, **approval))
            assert upgrade.expand(owner, **make_plan) == plan
            owner.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                f"REVOKE {access} FROM hookstride_prod_go_legacy"
            )
        owner.execute("CREATE TABLE hookstride_data.ops_workspace_hold_unversioned (id uuid)")
        assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(owner, **approval))
        assert owner.execute(
            "SELECT to_regclass('hookstride_data.ops_workspace_hold_unversioned') IS NOT NULL"
        ).fetchone() == (True,)
        # This table models an ambiguous pre-install and is fixture-only.
        owner.execute("DROP TABLE hookstride_data.ops_workspace_hold_unversioned")
        result = upgrade.expand(owner, **approval)
        assert len(result["installed_catalog_sha256"]) == 64
        assert owner.execute(
            "SELECT event_id, scope_project FROM hookstride_data.delivery_outbox ORDER BY event_id"
        ).fetchall() == original_queue
        refresh_dsn = make_conninfo(dsn, user=upgrade.FLEET_PUBLISHER)
        with psycopg.connect(refresh_dsn, autocommit=True) as refresh:
            assert refresh.execute("SELECT hookstride_data.verify_production_publisher(%s)", (
                uid(1),
            )).fetchone() == (True,)
            assert_raises(psycopg.errors.InsufficientPrivilege, lambda: publication(
                refresh, held=True, version=0, request=uuid4(),
            ))
        with psycopg.connect(make_conninfo(dsn, user=OPS), autocommit=True) as publisher:
            assert_raises(psycopg.errors.InsufficientPrivilege, lambda: publisher.execute(
                "SELECT 1 FROM hookstride_data.ops_workspace_hold_release"
            ))
            assert_raises(psycopg.errors.InsufficientPrivilege, lambda: publication(
                publisher, held=True, version=0, request=uuid4(), projects=[uid(11)],
            ))
            assert publication(publisher, held=True, version=0, request=uuid4()) == 1
            assert upgrade.expand(owner, **approval) == result
            owner.execute("""UPDATE hookstride_data.ops_workspace_hold_release
                             SET source_sha256=repeat('0',64)""")
            assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(owner, **approval))
            assert_raises(psycopg.errors.ObjectNotInPrerequisiteState, lambda: publication(
                publisher, held=False, version=1, request=uuid4(),
            ))
            owner.execute("UPDATE hookstride_data.ops_workspace_hold_release SET source_sha256=%s",
                          (result["source_sha256"],))
            assert owner.execute(
                "SELECT held,version FROM hookstride_data.ops_workspace_hold_projection"
            ).fetchall() == [(True, 1)]
            owner.execute("""
                ALTER TABLE hookstride_data.delivery_outbox
                DISABLE TRIGGER ops_workspace_outbox_acquisition
            """)
            assert_raises(upgrade.ExpansionRefused, lambda: upgrade.expand(owner, **approval))
            assert_raises(psycopg.errors.ObjectNotInPrerequisiteState, lambda: publication(
                publisher, held=False, version=1, request=uuid4(),
            ))
            owner.execute("""
                ALTER TABLE hookstride_data.delivery_outbox
                ENABLE TRIGGER ops_workspace_outbox_acquisition
            """)
            assert upgrade.expand(owner, **make_plan) == result
            late_request = uuid4()
            late_deadline = owner.execute(
                "SELECT clock_timestamp()+interval '3 seconds'"
            ).fetchone()[0]

            def commit_expired_release():
                with publisher.transaction():
                    assert publication(
                        publisher, held=False, version=1, request=late_request,
                        deadline=late_deadline,
                    ) == 2
                    publisher.execute("SELECT pg_sleep(3.1)")

            try:
                commit_expired_release()
            except psycopg.errors.InvalidParameterValue as exc:
                assert exc.diag.message_primary == "Workspace Ops commit deadline expired"
            else:
                raise AssertionError("Fresh restore committed after its deadline.")
            assert owner.execute(
                "SELECT held,version FROM hookstride_data.ops_workspace_hold_projection"
            ).fetchall() == [(True, 1)]
            assert owner.execute(
                "SELECT count(*) FROM hookstride_data.ops_workspace_hold_receipts"
            ).fetchone() == (1,)
            assert_raises(psycopg.errors.InvalidParameterValue, lambda: publication(
                publisher, held=False, version=1, request=late_request, deadline=late_deadline,
            ))
            request = uuid4()
            deadline = owner.execute(
                "SELECT clock_timestamp()+interval '3 seconds'"
            ).fetchone()[0]
            assert publication(publisher, held=False, version=1, request=request,
                               deadline=deadline) == 2
            publisher.execute("SELECT pg_sleep(3.1)")
            assert publication(publisher, held=False, version=1, request=request,
                               deadline=deadline) == 2
            assert owner.execute(
                "SELECT count(*) FROM hookstride_data.ops_workspace_hold_receipts"
            ).fetchone() == (2,)
        print("Ops expansion passed: rollback, rerun, role isolation, drift, and retained work.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture_dsn")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    run(args.fixture_dsn, prepare_only=args.prepare_only)
