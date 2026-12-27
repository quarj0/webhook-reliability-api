"""Independent Ops aggregate contracts and disposable PG function-only scope."""

import json
import os
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from django.db import DatabaseError, connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import make_conninfo

from apps.operator_dashboard.fleet_aggregate import read_django, read_go, validate_go
from apps.operator_dashboard.go_diagnostics import HistoryUnavailable
from apps.webhooks.models import Account, Endpoint, Event, Project
from tests.test_operator_dashboard import access_assertion as imported_access_fixture

access_assertion = imported_access_fixture
_ROUTE = "/internal/operator/v2/aggregate/"


@pytest.mark.django_db(transaction=True)
def test_signed_overview_scope_only(client, access_assertion, settings):
    settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = frozenset()
    settings.HOOKSTRIDE_OPS_GO_FLEET_READ_DSN = ""
    # Access overview scope intentionally requires the dedicated signed assertion
    # and explicit operator allowlist; no customer credential grants access.
    with patch("apps.operator_dashboard.fleet_aggregate.read_django") as read:
        for assertion in ("", "invalid", access_assertion(email="customer@example.test"),
                          access_assertion(aud=["wrong-app"])):
            response = client.get(_ROUTE, headers={"X-Hookstride-Operator-Assertion": assertion})
            assert response.status_code == 403
        read.assert_not_called()
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    def capture_snapshot(*args, **kwargs):
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SHOW transaction_isolation")
                assert cursor.fetchone()[0] == "repeatable read"
                cursor.execute("SHOW transaction_read_only")
                assert cursor.fetchone()[0] == "on"
        return read_django(*args, **kwargs)

    with patch("apps.operator_dashboard.fleet_aggregate.read_django", side_effect=capture_snapshot):
        response = client.get(_ROUTE, headers=headers)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    assert response.json()["combined_totals"] is None
    assert response.json()["sources"]["go"] == {"available": False, "report": None}
    assert client.post(_ROUTE, headers=headers).status_code == 405
    assert client.get(_ROUTE + "?project=anything", headers=headers).status_code == 400


@override_settings(HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS=frozenset())
class FleetAggregateTests(TransactionTestCase):
    def test_authorization_before_queries(self):
        with (
            patch(
                "apps.operator_dashboard.fleet_aggregate.authorized_operator", return_value=False
            ),
            patch("apps.operator_dashboard.fleet_aggregate.read_go") as go,
            patch("apps.operator_dashboard.fleet_aggregate.read_django") as django,
        ):
            self.assertEqual(self.client.get(_ROUTE).status_code, 403)
            go.assert_not_called()
            django.assert_not_called()

    def test_legacy_source_excludes_handoff_but_includes_internal_queue(self):
        account = Account.objects.create(name="Legacy", slug="legacy")
        legacy = Project.objects.create(account=account, name="Legacy", slug="legacy")
        handoff = Project.objects.create(account=account, name="Go", slug="go")
        for project in (legacy, handoff):
            endpoint = Endpoint.objects.create(
                project=project, name="receiver", url="https://receiver.example.com"
            )
            Event.objects.create(endpoint=endpoint, event_type="invoice.paid", payload={})
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        handoff.django_admission_epoch = uuid4()
        handoff.save(update_fields=["django_admission_epoch"])
        result = read_django(timezone.now(), 7, [])
        self.assertEqual(result["history"]["accepted"], 1)
        self.assertEqual(result["queue"]["due"], 1)
        excluded = read_django(timezone.now(), 7, [account.pk])
        self.assertEqual(excluded["history"]["accepted"], 0)
        self.assertEqual(excluded["queue"]["due"], 1)

    def test_partial_report_is_not_zero_and_duplicate_period_denied(self):
        with (
            patch("apps.operator_dashboard.fleet_aggregate.authorized_operator", return_value=True),
            patch(
                "apps.operator_dashboard.fleet_aggregate.read_go", side_effect=HistoryUnavailable
            ),
        ):
            response = self.client.get(_ROUTE + "?days=7")
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertIsNone(response.json()["combined_totals"])
            self.assertEqual(response.json()["sources"]["go"], {"available": False, "report": None})
            self.assertEqual(self.client.get(_ROUTE + "?days=1&days=7").status_code, 400)
            self.assertEqual(self.client.get(_ROUTE + "?days=7&project=anything").status_code, 400)

    @override_settings(HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID=str(uuid4()))
    def test_go_dsn_rejects_unverified_transport_or_role(self):
        for dsn in (
            "postgresql://other:synthetic@example.test:5432/hookstride?sslmode=verify-full",
            "postgresql://hookstride_ops_fleet_reader:synthetic@example.test:5432/hookstride"
            "?sslmode=require",
            "postgresql://hookstride_ops_fleet_reader:synthetic@example.test:5432/hookstride"
            "?sslmode=verify-full&sslrootcert=/ca&channel_binding=require&options=-crole%3Dother",
        ):
            with (
                self.settings(HOOKSTRIDE_OPS_GO_FLEET_READ_DSN=dsn),
                patch("apps.operator_dashboard.fleet_aggregate.psycopg.connect") as connect,
            ):
                with self.assertRaises(HistoryUnavailable):
                    read_go(7, [])
                connect.assert_not_called()

    def test_go_receipt_rejects_wrong_target_and_bad_totals(self):
        now = timezone.now()
        target = uuid4()
        record = {
            "contractVersion": 2,
            "target": str(target),
            "days": 1,
            "coverage": "active_commissioned_production_projects",
            "asOf": now.isoformat(),
            "start": now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
            "projects": 1,
            "activeProductionOutsideCoverage": 0,
            "historyLowerBound": None,
            "queueLowerBound": None,
            "history": {
                "accepted": 1,
                "pending": 1,
                "delivering": 0,
                "delivered": 0,
                "failed": 0,
                "held_for_credits": 0,
                "expired_for_credits": 0,
                "other": 0,
            },
            "queue": {
                "due": 1,
                "scheduled": 0,
                "delivering": 0,
                "expired": 0,
                "oldest_due_seconds": 1,
            },
        }
        self.assertEqual(validate_go(record, target, 1)["history"]["accepted"], 1)
        with self.assertRaises(HistoryUnavailable):
            validate_go({**record, "unexpected": "invalid receipt"}, target, 1)
        malformed = {**record, "queue": {**record["queue"], "due": 0,
                                         "oldest_due_seconds": "invalid"}}
        with self.assertRaises(HistoryUnavailable):
            validate_go(malformed, target, 1)
        malformed["queue"]["oldest_due_seconds"] = None
        self.assertEqual(validate_go(malformed, target, 1)["queue"]["due"], 0)
        with self.assertRaises(HistoryUnavailable):
            validate_go(record, uuid4(), 1)
        record["history"]["accepted"] = 2
        with self.assertRaises(HistoryUnavailable):
            validate_go(record, target, 1)
        record["history"] = None
        record["historyLowerBound"] = 100001
        self.assertEqual(validate_go(record, target, 1)["history_lower_bound"], 100001)


@skipUnless(connection.vendor == "postgresql", "disposable PostgreSQL required")
class FleetFunctionTests(TransactionTestCase):
    def test_exact_role_target_scope_and_no_direct_table_grant(self):
        # Deliberately execute only in a Django-created disposable test DB.
        self.assertTrue(connection.settings_dict["NAME"].startswith("test_"))
        self.assertIn(connection.settings_dict["HOST"], {"localhost", "127.0.0.1"})
        target, workspace, excluded, project, internal, uncommissioned = (uuid4() for _ in range(6))
        stale, foreign, sealed, expired, bad_handoff, missing_grant_project = (
            uuid4() for _ in range(6)
        )
        allocations = {key: uuid4() for key in (
            project, internal, uncommissioned, stale,
            foreign, sealed, expired, bad_handoff, missing_grant_project,
        )}
        role = "hookstride_ops_fleet_reader"
        with connection.cursor() as cursor:
            cursor.execute("CREATE SCHEMA hookstride_data")
            self.addCleanup(self.cleanup_fixture)
            cursor.execute("CREATE ROLE hookstride_ops_fleet_reader LOGIN NOINHERIT NOSUPERUSER "
                           "NOBYPASSRLS PASSWORD 'synthetic-ops-reader-only'")
            cursor.execute("CREATE ROLE hookstride_prod_go_worker LOGIN NOINHERIT")
            cursor.execute("CREATE ROLE hookstride_prod_go_publisher LOGIN NOINHERIT")
            cursor.execute("""
                CREATE TABLE hookstride_data.workspace_escrow_authority(
                    singleton bool PRIMARY KEY,id uuid);
                CREATE TABLE hookstride_data.projects(
                    id uuid PRIMARY KEY, environment text, active bool,
                    config_expires_at timestamptz,
                    delivery_authority_epoch bigint, delivery_authority_login oid,
                    delivery_publisher_login oid, delivery_authority_handoff_epoch uuid,
                    delivery_authority_allocation_id uuid, delivery_authority_grant_epoch bigint);
                CREATE TABLE hookstride_data.workspace_intake_projects(
                    project_id uuid PRIMARY KEY,workspace_id uuid);
                CREATE TABLE hookstride_data.workspace_intake_grants(
                    allocation_id uuid PRIMARY KEY,workspace_id uuid,allocation_epoch bigint,
                    sealed_at timestamptz,expires_at timestamptz);
                CREATE TABLE hookstride_data.workspace_intake_grant_projects(
                    allocation_id uuid,project_id uuid,PRIMARY KEY(allocation_id,project_id));
                CREATE SEQUENCE hookstride_data.private_sequence;
                CREATE TABLE hookstride_data.events(
                    id uuid PRIMARY KEY,project_id uuid,destination_id uuid,
                    status text,created_at timestamptz);
                CREATE TABLE hookstride_data.delivery_outbox(
                    event_id uuid PRIMARY KEY,scope_project uuid,scope_destination uuid,
                    available_at timestamptz,lease_token uuid);
            """)
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_escrow_authority VALUES(true,%s)", [target]
            )
            for p, w, epoch in [
                (project, workspace, 1),
                (internal, excluded, 1),
                (uncommissioned, workspace, 0),
                (stale, workspace, 1),
                (foreign, workspace, 1),
                (sealed, workspace, 1),
                (expired, workspace, 1),
                (bad_handoff, workspace, 1),
                (missing_grant_project, workspace, 1),
            ]:
                cursor.execute(
                    """
                    INSERT INTO hookstride_data.projects VALUES(
                       %s,'production',true,now()+interval '1 hour',%s,
                       'hookstride_prod_go_worker'::regrole::oid,
                       'hookstride_prod_go_publisher'::regrole::oid,%s,%s,1)
                """,
                    [p, epoch,
                     uuid4() if p != bad_handoff else '00000000-0000-0000-0000-000000000000',
                     allocations[p]],
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)", [p, w]
                )
                cursor.execute("""
                    INSERT INTO hookstride_data.workspace_intake_grants VALUES(
                      %s,%s,%s,CASE WHEN %s THEN now() END,
                      CASE WHEN %s THEN now()-interval '1 minute' ELSE now()+interval '1 hour' END)
                """, [allocations[p], uuid4() if p == foreign else w,
                       2 if p == stale else 1, p == sealed, p == expired])
                if p != missing_grant_project:
                    cursor.execute(
                        "INSERT INTO hookstride_data.workspace_intake_grant_projects VALUES(%s,%s)",
                        [allocations[p], p],
                    )
                event, destination = uuid4(), uuid4()
                cursor.execute(
                    "INSERT INTO hookstride_data.events VALUES(%s,%s,%s,'pending',now())",
                    [event, p, destination],
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.delivery_outbox VALUES(%s,%s,%s,now(),NULL)",
                    [event, p, destination],
                )
            cursor.execute(Path("dataplane/ops_fleet_aggregate_v2_draft.sql").read_text())
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_ops TO hookstride_ops_fleet_reader")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION "
                "hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[]) "
                "TO hookstride_ops_fleet_reader"
            )
            # Actual restricted TCP login on this disposable local PostgreSQL.
            with psycopg.connect(host=connection.settings_dict["HOST"],
                                 port=connection.settings_dict["PORT"],
                                 dbname=connection.settings_dict["NAME"], user=role,
                                 password="synthetic-ops-reader-only", sslmode="disable") as db:
                self.assertEqual(
                    db.execute("SELECT session_user,current_user").fetchone(), (role, role)
                )
                observed = db.execute(
                    "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,%s::uuid[])",
                    [target, [excluded]],
                ).fetchone()[0]
                self.assertEqual(observed["projects"], 2)
                self.assertEqual(observed["activeProductionOutsideCoverage"], 7)
                self.assertEqual(observed["queue"]["due"], 2)
            ca = os.environ.get("HOOKSTRIDE_OPS_TEST_CA")
            if ca:
                # Only the dedicated hosted PG service is configured with this
                # synthetic CA; execute the actual production read adapter.
                dsn = make_conninfo(host=connection.settings_dict["HOST"],
                                    port=connection.settings_dict["PORT"],
                                    dbname=connection.settings_dict["NAME"], user=role,
                                    password="synthetic-ops-reader-only",
                                    sslmode="verify-full", sslrootcert=ca,
                                    channel_binding="require")
                with self.settings(HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID=str(target),
                                   HOOKSTRIDE_OPS_GO_FLEET_READ_DSN=dsn):
                    receipt = read_go(7, [excluded])
                    self.assertEqual(receipt["projects"], 2)
                    self.assertEqual(receipt["active_production_outside_coverage"], 7)
                    self.assertEqual(receipt["history"]["accepted"], 1)
                # A same-signature/ACL definer with even a harmless body
                # change is not the exact reviewed authority.
                cursor.execute(
                    "SELECT pg_get_functiondef("
                    "'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure)"
                )
                definition = cursor.fetchone()[0]
                self.assertIn("DECLARE", definition)
                cursor.execute(definition.replace(
                    "DECLARE", "DECLARE\n    -- synthetic definition drift", 1,
                ))
                try:
                    with psycopg.connect(dsn) as reader:
                        self.assertEqual(reader.execute(
                            "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                            [target],
                        ).fetchone()[0]["projects"], 2)
                    with (
                        self.settings(HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID=str(target),
                                      HOOKSTRIDE_OPS_GO_FLEET_READ_DSN=dsn),
                        self.assertRaises(HistoryUnavailable),
                    ):
                        read_go(7, [excluded])
                finally:
                    cursor.execute(definition)
                with self.settings(HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID=str(target),
                                   HOOKSTRIDE_OPS_GO_FLEET_READ_DSN=dsn):
                    self.assertEqual(read_go(7, [excluded])["projects"], 2)
                wrong_ca_dsn = make_conninfo(dsn, sslrootcert=ca + ".missing")
                with (
                    self.settings(HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID=str(target),
                                  HOOKSTRIDE_OPS_GO_FLEET_READ_DSN=wrong_ca_dsn),
                    self.assertRaises(HistoryUnavailable),
                ):
                    read_go(7, [excluded])
                print("\nPASS actual restricted TLS verify-full channel-binding Ops adapter",
                      flush=True)
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                cursor.execute(
                    "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,%s::uuid[])",
                    [target, [excluded]],
                )
                value = cursor.fetchone()[0]
                value = json.loads(value) if isinstance(value, str) else value
                self.assertEqual(value["projects"], 2)
                self.assertEqual(value["activeProductionOutsideCoverage"], 7)
                self.assertEqual(value["history"]["accepted"], 1)
                self.assertEqual(value["queue"]["due"], 2)
                with self.assertRaises(DatabaseError):
                    cursor.execute("SELECT * FROM hookstride_data.events")
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [uuid4()],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            # A retained authenticated session must lose aggregate access
            # immediately when its reader login expires. Expired worker or
            # publisher logins cannot count as covered project authority.
            tls = ({"sslmode": "verify-full", "sslrootcert": ca, "channel_binding": "require"}
                   if ca else {"sslmode": "disable"})
            with psycopg.connect(
                host=connection.settings_dict["HOST"], port=connection.settings_dict["PORT"],
                dbname=connection.settings_dict["NAME"], user=role,
                password="synthetic-ops-reader-only", autocommit=True, **tls,
            ) as retained_reader:
                cursor.execute("ALTER ROLE hookstride_ops_fleet_reader VALID UNTIL '2000-01-01'")
                try:
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        retained_reader.execute(
                            "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                            [target],
                        )
                finally:
                    cursor.execute("ALTER ROLE hookstride_ops_fleet_reader VALID UNTIL 'infinity'")
                self.assertEqual(retained_reader.execute(
                    "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                    [target],
                ).fetchone()[0]["projects"], 2)
                for authority in ("hookstride_prod_go_worker", "hookstride_prod_go_publisher"):
                    cursor.execute(sql.SQL("ALTER ROLE {} VALID UNTIL '2000-01-01'").format(
                        sql.Identifier(authority),
                    ))
                    try:
                        coverage = retained_reader.execute(
                            "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                            [target],
                        ).fetchone()[0]
                        self.assertEqual(coverage["projects"], 0)
                        self.assertEqual(coverage["activeProductionOutsideCoverage"], 9)
                        self.assertEqual(coverage["history"]["accepted"], 0)
                    finally:
                        cursor.execute(sql.SQL("ALTER ROLE {} VALID UNTIL 'infinity'").format(
                            sql.Identifier(authority),
                        ))
                    self.assertEqual(retained_reader.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    ).fetchone()[0]["projects"], 2)
            cursor.execute(
                """
                INSERT INTO hookstride_data.events
                SELECT gen_random_uuid(),%s,gen_random_uuid(),'delivered',now()
                FROM generate_series(1,100001)
            """,
                [project],
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                cursor.execute(
                    "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,%s::uuid[])",
                    [target, [excluded]],
                )
                data = cursor.fetchone()[0]
                data = json.loads(data) if isinstance(data, str) else data
                self.assertIsNone(data["history"])
                self.assertEqual(data["historyLowerBound"], 100001)
                self.assertEqual(data["queue"]["due"], 2)
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            # Revoked PUBLIC execution and no arbitrary direct reader privileges.
            cursor.execute(
                "CREATE ROLE hookstride_ops_fleet_negative LOGIN NOSUPERUSER NOBYPASSRLS"
            )
            self.addCleanup(self.cleanup_negative_role)
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO hookstride_ops_fleet_negative")
            cursor.execute(
                "SELECT has_function_privilege(%s,%s,'EXECUTE')",
                ["hookstride_ops_fleet_negative",
                 "hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])"],
            )
            self.assertFalse(cursor.fetchone()[0])
            cursor.execute("SET SESSION AUTHORIZATION hookstride_ops_fleet_negative")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(
                "GRANT hookstride_ops_fleet_reader TO hookstride_ops_fleet_negative "
                "WITH INHERIT FALSE, SET TRUE"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(
                "REVOKE hookstride_ops_fleet_reader FROM hookstride_ops_fleet_negative"
            )
            cursor.execute(sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(connection.settings_dict["NAME"]), sql.Identifier(role),
            ))
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(
                sql.Identifier(connection.settings_dict["NAME"]), sql.Identifier(role),
            ))
            # Even authenticated exact reader must fail with an unsafe grant.
            cursor.execute("CREATE TABLE public.ops_confidential_fixture (secret text)")
            self.addCleanup(self.cleanup_public_fixture)
            cursor.execute(
                "GRANT SELECT(secret) ON public.ops_confidential_fixture TO "
                "hookstride_ops_fleet_reader"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(
                "REVOKE SELECT(secret) ON public.ops_confidential_fixture FROM "
                "hookstride_ops_fleet_reader"
            )
            cursor.execute(
                "GRANT SELECT ON public.ops_confidential_fixture TO "
                "hookstride_ops_fleet_reader"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(
                "REVOKE SELECT ON public.ops_confidential_fixture FROM "
                "hookstride_ops_fleet_reader"
            )
            cursor.execute("CREATE FUNCTION public.ops_confidential_fixture_read() RETURNS text "
                           "LANGUAGE sql SECURITY DEFINER AS "
                           "'SELECT secret FROM public.ops_confidential_fixture LIMIT 1'")
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP FUNCTION public.ops_confidential_fixture_read()")
            cursor.execute(
                "CREATE FUNCTION public.ops_confidential_trigger() RETURNS trigger "
                "LANGUAGE plpgsql SECURITY DEFINER AS 'BEGIN RETURN NEW; END;'"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP FUNCTION public.ops_confidential_trigger()")
            cursor.execute("CREATE TABLE hookstride_ops.unexpected(id int)")
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP TABLE hookstride_ops.unexpected")

            cursor.execute("CREATE FUNCTION hookstride_data.unrelated() RETURNS int "
                           "LANGUAGE sql AS 'SELECT 1'")
            # Existing PUBLIC invoker functions are inaccessible without Go
            # schema USAGE; do not revoke the current runtime's privileges.
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute("SELECT hookstride_data.unrelated()")
                cursor.execute(
                    "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                    [target],
                )
                self.assertIsNotNone(cursor.fetchone())
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("GRANT EXECUTE ON FUNCTION hookstride_data.unrelated() "
                           "TO hookstride_ops_fleet_reader")
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP FUNCTION hookstride_data.unrelated()")
            for grantee, schema in (
                (role, "hookstride_data"),
                ("hookstride_ops_fleet_negative", "hookstride_ops"),
            ):
                cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(grantee),
                ))
                cursor.execute(f"SET SESSION AUTHORIZATION {role}")
                try:
                    with self.assertRaises(DatabaseError):
                        cursor.execute(
                            "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                            [target],
                        )
                finally:
                    cursor.execute("RESET SESSION AUTHORIZATION")
                cursor.execute(sql.SQL("REVOKE USAGE ON SCHEMA {} FROM {}").format(
                    sql.Identifier(schema), sql.Identifier(grantee),
                ))
            cursor.execute("GRANT EXECUTE ON FUNCTION "
                           "hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[]) "
                           "TO hookstride_ops_fleet_reader WITH GRANT OPTION")
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION "
                           "hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[]) "
                           "FROM hookstride_ops_fleet_reader")
            cursor.execute(
                "GRANT USAGE ON SEQUENCE hookstride_data.private_sequence TO "
                "hookstride_ops_fleet_reader"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(
                "REVOKE USAGE ON SEQUENCE hookstride_data.private_sequence FROM "
                "hookstride_ops_fleet_reader"
            )
            cursor.execute("GRANT CREATE ON SCHEMA hookstride_data TO hookstride_ops_fleet_reader")
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute(
                "REVOKE CREATE ON SCHEMA hookstride_data FROM hookstride_ops_fleet_reader"
            )
            cursor.execute(
                "GRANT SELECT (id) ON hookstride_data.events TO hookstride_ops_fleet_reader"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")

    @staticmethod
    def cleanup_public_fixture():
        with connection.cursor() as cursor:
            cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP FUNCTION IF EXISTS public.ops_confidential_fixture_read()")
            cursor.execute("DROP FUNCTION IF EXISTS public.ops_confidential_trigger()")
            cursor.execute("DROP TABLE IF EXISTS public.ops_confidential_fixture")

    @staticmethod
    def cleanup_negative_role():
        with connection.cursor() as cursor:
            cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP OWNED BY hookstride_ops_fleet_negative")
            cursor.execute("DROP ROLE hookstride_ops_fleet_negative")

    @staticmethod
    def cleanup_fixture():
        with connection.cursor() as cursor:
            cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_ops CASCADE")
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
            cursor.execute("DROP OWNED BY hookstride_ops_fleet_reader")
            cursor.execute("DROP ROLE hookstride_ops_fleet_reader")
            cursor.execute("DROP ROLE hookstride_prod_go_worker")
            cursor.execute("DROP ROLE hookstride_prod_go_publisher")
