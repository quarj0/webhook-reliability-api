"""Actual disposable same-database authority installation; never deploys or commissions."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.db import connection, transaction
from django.test import TransactionTestCase
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]
SQL_ORDER = (
    "paid_pending_publisher_draft.sql",
    "delivery_claim_authority_draft.sql",
    "delivery_retention_authority.sql",
    "event_plan_meter.sql",
    "event_plan_financial_reconciliation.sql",
    "custom_period_foundation.sql",
    "custom_scope_roster.sql",
    "versioned_outbound_acceptance_witness.sql",
    "polling_control_authority.sql",
    "polling_runtime_authority.sql",
    "polling_role_readiness.sql",
    "polling_lease_schema.sql",
    "polling_leases.sql",
    "polling_projection.sql",
    "event_plan_polling.sql",
    "event_plan_holds.sql",
    "custom_period_meter.sql",
    "event_plan_outbound_acceptance.sql",
    "event_plan_funded_retention.sql",
    "event_plan_inbound_acceptance.sql",
    "custom_inbound_meter.sql",
    "event_plan_inbound_holds.sql",
    "custom_held_meter.sql",
    "custom_financial_reconciliation.sql",
    "event_plan_scope_publisher.sql",
    "custom_scope_publisher.sql",
    "custom_delivery_authority.sql",
    "common_versioned_delivery_prune.sql",
    "custom_billing_router_witness.sql",
    "versioned_billing_router.sql",
    "versioned_billing_role_heartbeat.sql",
    "versioned_billing_connection_identity.sql",
    "versioned_delivery_project_commission.sql",
    "experimental/scheduled_replay_reservation.sql",
    "experimental/scheduled_replay_publication.sql",
    "experimental/scheduled_replay_due.sql",
    "experimental/lease_replay_recovery.sql",
    "experimental/lease_replay_publication.sql",
    "versioned_auto_replay_authority.sql",
    "versioned_polling_publication.sql",
    "versioned_polling_group_scope.sql",
    "versioned_inbound_scope_publisher.sql",
    "versioned_reference_owner.sql",
    "versioned_hold_expiry_notice.sql",
    "inbound_mtls_bound.sql",
    "inbound_mtls_publish.sql",
    "delivery_mtls_authority.sql",
    "versioned_mtls_delivery_publication.sql",
    "versioned_mtls_funded_continuity.sql",
    "versioned_mtls_client_ingress.sql",
    "versioned_mtls_client_readiness.sql",
    "versioned_hold_worker_runtime.sql",
    "versioned_billing_operational_readiness.sql",
    "versioned_saml_commercial_authority.sql",
    "versioned_billing_operational_status.sql",
    "versioned_paid_activation_configuration.sql",
    "versioned_paid_configuration_witness.sql",
    "versioned_paid_inbound_projection.sql",
    "versioned_paid_polling_projection.sql",
    "versioned_paid_mtls_projection.sql",
    "versioned_paid_replay_projection.sql",
    "versioned_private_control_source.sql",
    "versioned_private_control_proof.sql",
    "versioned_private_control_wire_readiness.sql",
)
EXPLICIT_TRANSACTIONS = frozenset(
    path for path in SQL_ORDER if path.startswith("experimental/")
)


def dormant_schema_digest():
    entries = []
    for path in SQL_ORDER:
        content = (ROOT / "dataplane" / path).read_bytes()
        entries.append({"path": path, "sha256": hashlib.sha256(content).hexdigest()})
    canonical = json.dumps(
        {"format": "review-versioned-billing-schema-v1", "entries": entries},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def atomic_sql(path):
    source = (ROOT / "dataplane" / path).read_text(encoding="utf-8")
    boundaries = [
        line.strip() for line in source.splitlines()
        if line.strip() in {"BEGIN;", "COMMIT;"}
    ]
    expected = ["BEGIN;", "COMMIT;"] if path in EXPLICIT_TRANSACTIONS else []
    if boundaries != expected:
        raise RuntimeError("Unexpected transaction boundary in reviewed SQL.")
    if expected:
        source = "\n".join(
            line for line in source.splitlines() if line.strip() not in {"BEGIN;", "COMMIT;"}
        )
    return source


@skipUnless(os.environ.get("HOOKSTRIDE_TEST_EVENT_PLAN_METER") == "1", "Disposable real PG only")
class VersionedBillingCompleteSchemaInstallTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        cfg = connection.settings_dict
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        self.assertEqual(cfg["HOST"], "127.0.0.1")
        self.assertEqual(int(cfg["PORT"]), 55432)
        self.assertTrue(cfg["NAME"].startswith("test_hookstride_ci"))
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(),inet_server_port()")
            actual, port = cursor.fetchone()
            self.assertEqual(actual, cfg["NAME"])
            self.assertEqual(port, 5432)  # exact disposable container port, host mapped to 55432
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        binary = Path(os.environ["HOOKSTRIDE_EVENT_PLAN_TEST_GO_BINARY"])
        self.assertTrue(binary.is_file())
        dsn = make_conninfo(
            host=cfg["HOST"], port=cfg["PORT"], dbname=cfg["NAME"],
            user=cfg["USER"], password=cfg["PASSWORD"], sslmode="disable",
        )
        subprocess.run(
            [str(binary), "init-schema"], check=True, timeout=30, capture_output=True,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn, "PATH": os.defpath},
        )

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            if (
                cursor.fetchone()[0].startswith("test_hookstride_ci")
                and connection.settings_dict["HOST"] == "127.0.0.1"
                and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            ):
                cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        super().tearDown()

    def inventory(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT 'relation',c.relname FROM pg_class c
                  JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='hookstride_data'
                UNION ALL
                SELECT 'function',p.proname||'('||pg_get_function_identity_arguments(p.oid)||')'
                    ||':'||md5(pg_get_functiondef(p.oid))
                  FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                  WHERE n.nspname='hookstride_data' AND p.prokind IN('f','p')
                UNION ALL
                SELECT 'column',c.relname||'.'||a.attname||':'||
                    format_type(a.atttypid,a.atttypmod)||':'||a.attnotnull::text
                  FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
                  JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='hookstride_data' AND a.attnum>0 AND NOT a.attisdropped
                UNION ALL
                SELECT 'constraint',c.conname||':'||pg_get_constraintdef(c.oid)
                  FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace
                  WHERE n.nspname='hookstride_data'
                ORDER BY 1,2
            """)
            return cursor.fetchall()

    def test_actual_complete_dormant_schema_single_transaction(self):
        baseline = self.inventory()
        with transaction.atomic(durable=True), connection.cursor() as cursor:
            for path in SQL_ORDER[:3]:
                cursor.execute(atomic_sql(path))
            transaction.set_rollback(True)
        self.assertEqual(self.inventory(), baseline)
        self.assertEqual(len(SQL_ORDER), len(set(SQL_ORDER)))
        self.assertRegex(dormant_schema_digest(), r"^[a-f0-9]{64}$")
        with transaction.atomic(durable=True), connection.cursor() as cursor:
            cursor.execute("SELECT pg_current_xact_id()")
            xid = cursor.fetchone()[0]
            for path in SQL_ORDER:
                cursor.execute(atomic_sql(path))
                cursor.execute("SELECT pg_current_xact_id()")
                self.assertEqual(cursor.fetchone()[0], xid, path)
            cursor.execute("SELECT hookstride_data.versioned_billing_connection_pins_private()")
            self.assertEqual(cursor.fetchone(), (True,))
            cursor.execute("SELECT hookstride_data.versioned_hold_worker_normal_contract()")
            self.assertEqual(cursor.fetchone(), (True,))
            for relation in (
                "versioned_billing_connection_pin", "versioned_billing_role_commission",
                "versioned_billing_service_observation",
                "versioned_billing_router_runtime", "event_plan_outbound_runtime",
                "event_plan_inbound_runtime", "event_plan_scope_publisher_runtime",
                "custom_scope_publisher_runtime", "event_plan_meter_lots", "custom_period_grants",
                "versioned_hold_expiry_notice", "event_plan_hold_runtime",
                "versioned_mtls_inbound_binding", "versioned_paid_configuration_witness",
                "versioned_paid_configuration_receipts", "versioned_paid_owner_projection_witness",
            ):
                cursor.execute(f"SELECT count(*) FROM hookstride_data.{relation}")
                self.assertEqual(cursor.fetchone(), (0,), relation)
            cursor.execute("""
                SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conname='versioned_billing_role_commission_kind_check'
                  AND conrelid='hookstride_data.versioned_billing_role_commission'::regclass
            """)
            definition = cursor.fetchone()[0]
            for kind in (
                "outbound", "inbound", "event_scope", "custom_scope", "replay_worker",
                "replay_publisher", "polling_runtime", "polling_publisher", "polling_control",
                "inbound_scope", "mtls_publisher", "mtls_inbound_publisher",
                "mtls_listener", "mtls_writer", "hold_worker",
                "private_control_listener", "private_control_writer",
            ):
                self.assertIn("'" + kind + "'", definition)
        self.assertGreater(len(self.inventory()), len(baseline))
        # A schema is not an operational lease or financial authority.
        from apps.billing.custom_runtime import checkout_runtime_ready as custom_ready
        from apps.billing.event_plan_free import free_period_runtime_ready
        from apps.billing.event_plan_runtime import checkout_runtime_ready as event_ready
        from apps.billing.models import (
            CustomWorkspacePeriod,
            EventPlanFreePeriod,
            EventPlanPurchase,
        )

        self.assertFalse(EventPlanPurchase.objects.exists())
        self.assertFalse(CustomWorkspacePeriod.objects.exists())
        self.assertFalse(EventPlanFreePeriod.objects.exists())
        self.assertFalse(custom_ready(None, None, None))
        self.assertFalse(event_ready(None, None, None))
        self.assertFalse(free_period_runtime_ready(None, None, dormant_schema_digest()))
