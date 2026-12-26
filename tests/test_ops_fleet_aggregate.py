"""Independent Ops aggregate contracts and disposable PG function-only scope."""

from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.db import DatabaseError, connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.operator_dashboard.fleet_aggregate import read_django, validate_go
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
        role = "hookstride_ops_fleet_reader"
        with connection.cursor() as cursor:
            cursor.execute("CREATE SCHEMA hookstride_data")
            self.addCleanup(self.cleanup_fixture)
            cursor.execute("CREATE ROLE hookstride_ops_fleet_reader LOGIN NOSUPERUSER NOBYPASSRLS")
            cursor.execute("""
                CREATE TABLE hookstride_data.workspace_escrow_authority(
                    singleton bool PRIMARY KEY,id uuid);
                CREATE TABLE hookstride_data.projects(
                    id uuid PRIMARY KEY, environment text, active bool,
                    config_expires_at timestamptz,
                    delivery_authority_epoch bigint, delivery_authority_login oid,
                    delivery_publisher_login oid, delivery_authority_handoff_epoch uuid);
                CREATE TABLE hookstride_data.workspace_intake_projects(
                    project_id uuid PRIMARY KEY,workspace_id uuid);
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
            ]:
                cursor.execute(
                    """
                    INSERT INTO hookstride_data.projects VALUES(
                       %s,'production',true,now()+interval '1 hour',%s,1,2,gen_random_uuid())
                """,
                    [p, epoch],
                )
                cursor.execute(
                    "INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)", [p, w]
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
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO hookstride_ops_fleet_reader")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION "
                "hookstride_data.ops_fleet_aggregate_v2(uuid,integer,uuid[]) "
                "TO hookstride_ops_fleet_reader"
            )
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                cursor.execute(
                    "SELECT hookstride_data.ops_fleet_aggregate_v2(%s,7,%s::uuid[])",
                    [target, [excluded]],
                )
                import json

                value = cursor.fetchone()[0]
                value = json.loads(value) if isinstance(value, str) else value
                self.assertEqual(value["projects"], 2)
                self.assertEqual(value["activeProductionOutsideCoverage"], 1)
                self.assertEqual(value["history"]["accepted"], 1)
                self.assertEqual(value["queue"]["due"], 2)
                with self.assertRaises(DatabaseError):
                    cursor.execute("SELECT * FROM hookstride_data.events")
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_data.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [uuid4()],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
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
                    "SELECT hookstride_data.ops_fleet_aggregate_v2(%s,7,%s::uuid[])",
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
                 "hookstride_data.ops_fleet_aggregate_v2(uuid,integer,uuid[])"],
            )
            self.assertFalse(cursor.fetchone()[0])
            cursor.execute("SET SESSION AUTHORIZATION hookstride_ops_fleet_negative")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_data.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")
            # Even authenticated exact reader must fail with an unsafe grant.
            cursor.execute("GRANT CREATE ON SCHEMA hookstride_data TO hookstride_ops_fleet_reader")
            cursor.execute(f"SET SESSION AUTHORIZATION {role}")
            try:
                with self.assertRaises(DatabaseError):
                    cursor.execute(
                        "SELECT hookstride_data.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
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
                        "SELECT hookstride_data.ops_fleet_aggregate_v2(%s,7,ARRAY[]::uuid[])",
                        [target],
                    )
            finally:
                cursor.execute("RESET SESSION AUTHORIZATION")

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
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
            cursor.execute("DROP OWNED BY hookstride_ops_fleet_reader")
            cursor.execute("DROP ROLE hookstride_ops_fleet_reader")
