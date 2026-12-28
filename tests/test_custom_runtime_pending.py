"""Disposable PostgreSQL + actual Go schema pending/atomic activation proof."""
import hashlib
import json
import os
import subprocess
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from psycopg.conninfo import make_conninfo

from apps.billing.custom_periods import active_custom_period, pending_custom_period
from apps.billing.custom_runtime import (
    _publish_same_database_grant,
    _settle_old_free,
    activate_paid_custom_period,
    checkout_runtime_ready,
    legacy_intake_allowed,
    legacy_purchase_allowed,
    paid_period_activation_confirmed,
    reserve_pending_custom_period,
)
from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import (
    CustomGoPeriodAllocation,
    EventPlanCheckoutPolicy,
    EventPlanPurchase,
    WorkspaceEnterpriseContract,
    WorkspaceGoAllocation,
)
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord, ProjectSubscription
from apps.webhooks.models import Project
from tests import test_custom_checkout_authority as checkout
from tests import test_event_plan_checkout_authority as event_checkout
from tests.test_billing_payment_intents import initialize


@checkout.CONFIG
class CustomAutomaticActivationTests(TransactionTestCase):
    setUp = checkout.CustomCheckoutAuthorityTests.setUp
    preview = checkout.CustomCheckoutAuthorityTests.preview
    quote = checkout.CustomCheckoutAuthorityTests.quote
    accepted = checkout.CustomCheckoutAuthorityTests.accepted
    intent = checkout.CustomCheckoutAuthorityTests.intent
    provider_verification = checkout.CustomCheckoutAuthorityTests.provider_verification

    @skipUnless(
        os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"),
        "Provide the actual disposable Go schema fixture binary",
    )
    @patch(checkout.RUNTIME, return_value=True)
    @patch(checkout.INITIALIZE, side_effect=initialize)
    @patch(checkout.RATE)
    def test_automatic_custom_preparation_and_activation_one_transaction(
        self, rate, provider, runtime,
    ):
        binary=os.environ["HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"]
        self.assertTrue(Path(binary).is_file())
        cfg=connection.settings_dict
        self.assertEqual((cfg["HOST"],cfg["NAME"]),("127.0.0.1","test_hookstride_source_test"))
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"),"github-hosted")
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        dsn=make_conninfo(
            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
            user=cfg["USER"],password=cfg["PASSWORD"],sslmode="disable",
        )
        subprocess.run(
            [binary,"init-schema"],check=True,timeout=20,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL":dsn,"PATH":os.defpath},
            capture_output=True,
        )
        workspace=self.project.account_id
        with connection.cursor() as cursor:
            cursor.execute(Path("dataplane/custom_period_foundation.sql").read_text())
            cursor.execute("SELECT id FROM hookstride_data.workspace_escrow_authority "
                           "WHERE singleton")
            target=cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,monthly_limit) "
                "VALUES(%s,true,50000)",
                (self.project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                (self.project.pk,workspace),
            )
        old=WorkspaceGoAllocation.objects.create(
            workspace_id=workspace,target_id=target,epoch=1,month=self.now.date().replace(day=1),
            source=WorkspaceGoAllocation.Source.FREE,expires_at=self.now+timedelta(days=10),
            units=50_000,project_ids=[str(self.project.pk)],
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (workspace,old.month,old.pk,old.epoch,old.units,old.expires_at),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grant_projects "
                "(allocation_id,project_id) VALUES(%s,%s)",(old.pk,self.project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                "VALUES(%s,%s,7)",
                (self.project.pk,old.month),
            )
        rate.return_value=RateObservation(Decimal("10"),self.now)
        quoted=self.quote()
        self.assertEqual(quoted.status_code,201)
        self.assertEqual(self.intent(quoted.data).status_code,201)
        charge=BillingRecord.objects.get()
        runtime.return_value=False
        with patch(checkout.VERIFY,return_value=self.provider_verification(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id),"succeeded")
        period=pending_custom_period(workspace)
        args={"workspace_id":workspace,"period_id":period.pk,"target_id":target}
        with self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(**args)
        gate="apps.billing.custom_runtime.activation_runtime_ready"
        with (
            patch(gate,return_value=True),
            patch("apps.billing.custom_runtime._publish_same_database_grant",
                  side_effect=GoEscrowConflict("synthetic rollback after preparation")),
            self.assertRaises(GoEscrowConflict),
        ):
            activate_paid_custom_period(**args)
        self.assertFalse(CustomGoPeriodAllocation.objects.filter(period_id=period.pk).exists())
        period.refresh_from_db()
        self.assertIsNone(period.starts_at)
        old.refresh_from_db()
        self.assertIsNone(old.consumed)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_preparations")
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT sealed_at,consumed FROM hookstride_data.workspace_intake_grants "
                "WHERE allocation_id=%s",(old.pk,),
            )
            self.assertEqual(cursor.fetchone(),(None,7))
        from apps.billing.versioned_lifecycle import activate_verified_pending

        with patch(gate,return_value=True):
            self.assertEqual(activate_verified_pending(target,self.policy.runtime_manifest_digest),
                             (1,0))
        allocation=CustomGoPeriodAllocation.objects.get(period_id=period.pk)
        period.refresh_from_db()
        old.refresh_from_db()
        self.assertTrue(paid_period_activation_confirmed(period))
        self.assertEqual(period.ends_at-period.starts_at,timedelta(hours=720))
        self.assertEqual(old.consumed,7)
        self.assertEqual(allocation.activation_confirmed_at,period.starts_at)
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT p.period_id,p.billing_record_id,p.allocated,g.consumed,g.published_at
                   FROM hookstride_data.custom_period_preparations p
                   JOIN hookstride_data.custom_period_grants g ON g.period_id=p.period_id"""
            )
            self.assertEqual(cursor.fetchone(),
                             (period.pk,period.record_id,period.credit_units,0,period.starts_at))
        with self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(**args)

    def tearDown(self):
        cfg=connection.settings_dict
        self.assertEqual((cfg["HOST"],cfg["NAME"]),("127.0.0.1","test_hookstride_source_test"))
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"),"github-hosted")
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        super().tearDown()

class CustomPendingRuntimeTests(checkout.CustomCheckoutAuthorityTests):
    @skipUnless(
        os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"),
        "Provide the actual disposable Go schema fixture binary",
    )
    @patch(checkout.RUNTIME, return_value=True)
    @patch(checkout.INITIALIZE, side_effect=initialize)
    @patch(checkout.RATE)
    def test_pending_preparation_and_atomic_source_target_activation(self, rate, provider, runtime):
        # Use the actual reviewed Go schema binary on a named disposable
        # Django test database, never a caller-supplied live DSN.
        binary = os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY")
        self.assertTrue(binary and Path(binary).is_file())
        cfg = connection.settings_dict
        self.assertEqual(cfg["HOST"], "127.0.0.1")
        self.assertEqual(cfg["NAME"], "test_hookstride_source_test")
        dsn = make_conninfo(
            host=cfg["HOST"], port=cfg["PORT"], dbname=cfg["NAME"],
            user=cfg["USER"], password=cfg["PASSWORD"], sslmode="disable",
        )
        subprocess.run(
            [binary, "init-schema"], check=True, timeout=20,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn, "PATH": os.defpath},
            capture_output=True,
        )
        schema = Path("dataplane/custom_period_foundation.sql").read_text()
        with connection.cursor() as cursor:
            cursor.execute("CREATE ROLE custom_fixture_untrusted NOLOGIN")
            cursor.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                "GRANT SELECT ON TABLES TO custom_fixture_untrusted",
            )
        with (
            self.assertRaises(DatabaseError) as error,
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(schema)
        self.assertEqual(error.exception.__cause__.sqlstate, "42501")
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA hookstride_data "
                "REVOKE SELECT ON TABLES FROM custom_fixture_untrusted",
            )
            cursor.execute("GRANT pg_read_all_data TO custom_fixture_untrusted")
        with (
            self.assertRaises(DatabaseError) as error,
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(schema)
        self.assertEqual(error.exception.__cause__.sqlstate, "42501")
        with connection.cursor() as cursor:
            cursor.execute("REVOKE pg_read_all_data FROM custom_fixture_untrusted")
            cursor.execute(schema)
            cursor.execute(
                "SELECT has_table_privilege('custom_fixture_untrusted', "
                "'hookstride_data.custom_period_grants','SELECT'), "
                "has_function_privilege('custom_fixture_untrusted', "
                "'hookstride_data.guard_custom_period_grant()','EXECUTE')",
            )
            self.assertEqual(cursor.fetchone(), (False, False))
            cursor.execute("DROP ROLE custom_fixture_untrusted")
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            )
            target = cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,monthly_limit) "
                "VALUES(%s,true,50000)", (self.project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
                "VALUES(%s,%s)", (self.project.pk, self.project.account_id),
            )
        workspace = self.project.account_id
        old = WorkspaceGoAllocation.objects.create(
            workspace_id=workspace, target_id=target, epoch=1,
            month=self.now.date().replace(day=1), source=WorkspaceGoAllocation.Source.FREE,
            expires_at=self.now + timedelta(days=10), units=50_000,
            project_ids=[str(self.project.pk)],
        )
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (workspace, old.month, old.pk, old.epoch, old.units, old.expires_at),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grant_projects "
                "(allocation_id,project_id) VALUES(%s,%s)", (old.pk, self.project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted) "
                "VALUES(%s,%s,7)", (self.project.pk, old.month),
            )
        subscription = self.project.subscription
        subscription.provider = ProjectSubscription.Provider.DIRECT
        subscription.plan_code = "flex"
        subscription.status = ProjectSubscription.Status.ACTIVE
        subscription.metadata = {"flex_credits": 0}
        subscription.save(update_fields=["provider", "plan_code", "status", "metadata"])
        rate.return_value = RateObservation(Decimal("10"), self.now)
        quoted = self.quote()
        self.assertEqual(quoted.status_code, 201, quoted.data)
        self.assertEqual(self.intent(quoted.data).status_code, 201)
        charge = BillingRecord.objects.get()
        runtime.return_value = False
        with patch(checkout.VERIFY, return_value=self.provider_verification(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
        period = pending_custom_period(workspace)
        self.assertIsNotNone(period)
        self.assertIsNone(period.starts_at)
        self.assertTrue(legacy_intake_allowed(workspace))
        self.assertFalse(legacy_purchase_allowed(workspace))
        self.assertFalse(checkout_runtime_ready(self.project, self.policy, checkout.SELECTION))
        with self.assertRaises(GoEscrowConflict):
            reserve_pending_custom_period(
                workspace_id=workspace, period_id=period.pk, target_id=uuid4(),
            )
        allocation = reserve_pending_custom_period(
            workspace_id=workspace, period_id=period.pk, target_id=target,
        )
        self.assertEqual(allocation.units, 3_000_000)
        self.assertEqual(
            reserve_pending_custom_period(
                workspace_id=workspace, period_id=period.pk, target_id=target,
            ).pk, allocation.pk,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomGoPeriodAllocation.objects.filter(pk=allocation.pk).update(units=4_000_000)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomGoPeriodAllocation.objects.filter(pk=allocation.pk).delete()
        # A source-only stamp cannot claim that the target was sealed or
        # release paid history, even if every nullable field looks coherent.
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomGoPeriodAllocation.objects.filter(pk=allocation.pk).update(
                seal_requested_at=timezone.now(), sealed_at=timezone.now(),
                consumed=0, project_usage={}, reconciled_at=timezone.now(),
            )
        self.assertFalse(legacy_purchase_allowed(workspace))
        with self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)

        def prepare(projects):
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO hookstride_data.custom_period_preparations
                       (period_id,workspace_id,target_id,billing_record_id,project_ids,allocated,
                        project_limit,retention_days,delivery_capacity_per_second,payload_policy,
                        terms_sha256,runtime_manifest_digest,expires_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                             clock_timestamp()+interval '5 minutes')""",
                    (period.pk, workspace, target, period.record_id, projects,
                     period.credit_units, period.project_limit, period.retention_days,
                     period.delivery_capacity_per_second, period.payload_policy,
                     allocation.terms_digest, allocation.runtime_manifest_digest),
                )

        for invalid in ([self.project.pk, uuid4()], [self.project.pk, self.project.pk]):
            with self.assertRaises(DatabaseError) as error, transaction.atomic():
                prepare(invalid)
            self.assertEqual(error.exception.__cause__.sqlstate, "HSB02")
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE hookstride_data.event_plan_meter_lots "
                           "(workspace_id uuid NOT NULL,sealed_at timestamptz)")
            cursor.execute("INSERT INTO hookstride_data.event_plan_meter_lots VALUES(%s,NULL)",
                           (workspace,))
        with self.assertRaises(DatabaseError) as error, transaction.atomic():
            prepare([self.project.pk])
        self.assertEqual(error.exception.__cause__.sqlstate, "HSB02")
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE hookstride_data.event_plan_meter_lots")
        prepare([self.project.pk])
        # A direct coherent-looking source clock + escrow update cannot
        # create a paid activation without the exact persisted target grant.
        with self.assertRaises(IntegrityError) as witness_error, transaction.atomic():
            now = timezone.now()
            fake = WorkspaceEnterpriseContract.objects.create(
                workspace_id=workspace, reference=f"self-service-custom:{period.quote_id}",
                valid_from=now, valid_until=now+timedelta(days=30), approved_at=now,
            )
            type(period).objects.filter(pk=period.pk).update(
                contract=fake, starts_at=now, ends_at=now+timedelta(days=30),
                activation_digest="a"*64,
            )
            CustomGoPeriodAllocation.objects.filter(pk=allocation.pk).update(
                prepared_at=now, preparation_expires_at=now+timedelta(minutes=2),
                preparation_digest="b"*64, activation_confirmed_at=now,
                activation_digest="a"*64,
            )
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS wh_custom_paid_clock_target_witness, "
                               "wh_custom_escrow_target_witness IMMEDIATE")
        self.assertIn("Exact Custom target witness differs", str(witness_error.exception))
        period.refresh_from_db()
        self.assertIsNone(period.starts_at)
        self.assertIsNone(period.contract_id)
        runtime_gate = "apps.billing.custom_runtime.activation_runtime_ready"
        subscription.metadata = {"flex_credits": 1}
        subscription.save(update_fields=["metadata"])
        with patch(runtime_gate, return_value=True), self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        subscription.metadata = {"flex_credits": 0}
        subscription.save(update_fields=["metadata"])
        manual = WorkspaceEnterpriseContract.objects.create(
            workspace_id=workspace, reference="synthetic-unrelated-agreement",
            valid_from=self.now-timedelta(days=1), valid_until=self.now+timedelta(days=1),
        )
        with patch(runtime_gate, return_value=True), self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        manual.status = WorkspaceEnterpriseContract.Status.REVOKED
        manual.save(update_fields=["status"])

        # Inject target failure after tentative source stamp and old seal.
        # Every change must roll back atomically on actual PostgreSQL.
        with patch(runtime_gate, return_value=True), patch(
            "apps.billing.custom_runtime._publish_same_database_grant",
            side_effect=GoEscrowConflict("synthetic publication failure"),
        ), self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        period.refresh_from_db()
        old.refresh_from_db()
        self.assertIsNone(period.starts_at)
        self.assertIsNone(period.contract_id)
        self.assertIsNone(old.consumed)
        self.assertTrue(legacy_intake_allowed(workspace))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT sealed_at,consumed FROM hookstride_data.workspace_intake_grants "
                "WHERE allocation_id=%s", (old.pk,),
            )
            self.assertEqual(cursor.fetchone(), (None, 7))

        # Old accepted credit hold must finish under original terms, even if
        # logically expired. Exercise actual scoped expiry and notice logic.
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO hookstride_data.credit_holds
                   (project_id,workspace_id,units,items,routed_items,stored_bytes,
                    created_at,expires_at) VALUES(%s,%s,1,1,0,0,
                    clock_timestamp()-interval '2 minutes',clock_timestamp()-interval '1 minute')
                   RETURNING id,expires_at""", (self.project.pk, workspace),
            )
            hold_id,hold_expiry = cursor.fetchone()
            cursor.execute(
                "UPDATE hookstride_data.credit_hold_runtime SET active_items=1 "
                "WHERE singleton",
            )
            cursor.execute(
                """INSERT INTO hookstride_data.inbound_receipts
                   (project_id,source_id,external_id,fingerprint,routed,credit_hold_id,
                    credit_hold_status,credit_hold_expires_at) VALUES(%s,%s,'synthetic-old-hold',
                    %s,0,%s,'held_for_credits',%s)""",
                (self.project.pk,uuid4(),bytes(32),hold_id,hold_expiry),
            )
        with patch(runtime_gate, return_value=True), self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        period.refresh_from_db()
        old.refresh_from_db()
        self.assertIsNone(period.starts_at)
        self.assertIsNone(old.consumed)
        self.assertTrue(legacy_intake_allowed(workspace))
        with connection.cursor() as cursor:
            cursor.execute("SELECT sealed_at,consumed FROM hookstride_data.workspace_intake_grants "
                           "WHERE allocation_id=%s", (old.pk,))
            self.assertEqual(cursor.fetchone(),(None,7))
            cursor.execute("SELECT hookstride_data.expire_credit_hold(%s)", (hold_id,))
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute("SELECT credit_hold_status FROM hookstride_data.inbound_receipts "
                           "WHERE project_id=%s AND credit_hold_id=%s", (self.project.pk,hold_id))
            self.assertEqual(cursor.fetchone()[0],"expired_for_credits")
            cursor.execute("SELECT expired_units FROM hookstride_data.credit_hold_expiry_notices "
                           "WHERE workspace_id=%s", (workspace,))
            self.assertEqual(cursor.fetchone()[0],1)
            cursor.execute("SELECT consumed FROM hookstride_data.workspace_intake_grants "
                           "WHERE allocation_id=%s", (old.pk,))
            self.assertEqual(cursor.fetchone()[0],7)

        # Even an owner-only target can neither persist an orphan publication
        # nor start a paid period with no usable initial grant.
        with self.assertRaises(IntegrityError) as orphan, transaction.atomic():
            now = timezone.now()
            fake = WorkspaceEnterpriseContract.objects.create(
                workspace_id=workspace, reference=f"self-service-custom:{period.quote_id}",
                valid_from=now, valid_until=now+timedelta(days=30), approved_at=now,
            )
            with connection.cursor() as cursor:
                cursor.execute("UPDATE hookstride_data.workspace_intake_grants "
                               "SET sealed_at=clock_timestamp() WHERE allocation_id=%s", (old.pk,))
                _publish_same_database_grant(
                    cursor, period, allocation, now, now+timedelta(days=30), fake, "c"*64,
                )
                cursor.execute("SET CONSTRAINTS hookstride_data.custom_target_publication_witness "
                               "IMMEDIATE")
        self.assertIn("Custom source witness unavailable", str(orphan.exception))

        for mutation in ("sealed", "missing", "expired", "consumed"):
            def invalid_publication(*args, mutation=mutation):
                _publish_same_database_grant(*args)
                cursor = args[0]
                if mutation == "sealed":
                    cursor.execute("UPDATE hookstride_data.custom_period_grants "
                                   "SET sealed_at=clock_timestamp() WHERE period_id=%s",
                                   (period.pk,))
                elif mutation == "missing":
                    cursor.execute("UPDATE hookstride_data.custom_period_grants "
                                   "SET authority_until=NULL WHERE period_id=%s", (period.pk,))
                elif mutation == "expired":
                    cursor.execute("UPDATE hookstride_data.custom_period_grants "
                                   "SET authority_until=clock_timestamp() "
                                   "+ interval '100 milliseconds' "
                                   "WHERE period_id=%s", (period.pk,))
                    cursor.execute("SELECT pg_sleep(0.2)")
                else:
                    cursor.execute("UPDATE hookstride_data.custom_period_grants "
                                   "SET consumed=1 WHERE period_id=%s", (period.pk,))

            with (
                self.subTest(mutation=mutation),
                self.assertRaises(IntegrityError) as error,
                transaction.atomic(),
                patch(runtime_gate, return_value=True),
                patch("apps.billing.custom_runtime._publish_same_database_grant",
                      side_effect=invalid_publication),
            ):
                # Explicit savepoint owns the whole synthetic activation so
                # forced commit-time constraints can roll back every mutation.
                activate_paid_custom_period.__wrapped__(workspace_id=workspace, period_id=period.pk)
                with connection.cursor() as cursor:
                    cursor.execute("SET CONSTRAINTS wh_custom_paid_clock_target_witness, "
                                   "wh_custom_escrow_target_witness, "
                                   "hookstride_data.custom_target_publication_witness IMMEDIATE")
            self.assertIn("Custom first authority is unusable", str(error.exception))
            period.refresh_from_db()
            old.refresh_from_db()
            self.assertIsNone(period.starts_at)
            self.assertIsNone(old.consumed)
            self.assertTrue(legacy_intake_allowed(workspace))
            with connection.cursor() as cursor:
                cursor.execute("SELECT sealed_at,consumed "
                               "FROM hookstride_data.workspace_intake_grants "
                               "WHERE allocation_id=%s", (old.pk,))
                self.assertEqual(cursor.fetchone(), (None, 7))

        # Directly sealing the old target without its matching source final
        # ledger (or inventing a mismatched project usage map) must never
        # commit a new paid clock even when the Custom grant itself matches.
        for corrupt in ("unreconciled", "wrong_usage"):
            def invalid_old_settlement(cursor, allocation_row, corrupt=corrupt):
                if corrupt == "unreconciled":
                    cursor.execute("UPDATE hookstride_data.workspace_intake_grants "
                                   "SET sealed_at=clock_timestamp() WHERE allocation_id=%s",
                                   (old.pk,))
                    return [{"allocation":str(old.pk),"consumed":7,
                             "usage":{str(self.project.pk):7}}]
                result = _settle_old_free(cursor, allocation_row)
                WorkspaceGoAllocation.objects.filter(pk=old.pk).update(
                    project_usage={str(self.project.pk):6},
                )
                return result

            with (
                self.subTest(corrupt=corrupt),
                self.assertRaises(IntegrityError) as error,
                transaction.atomic(),
                patch(runtime_gate, return_value=True),
                patch("apps.billing.custom_runtime._settle_old_free",
                      side_effect=invalid_old_settlement),
            ):
                activate_paid_custom_period.__wrapped__(workspace_id=workspace, period_id=period.pk)
                with connection.cursor() as cursor:
                    cursor.execute("SET CONSTRAINTS wh_custom_paid_clock_target_witness, "
                                   "wh_custom_escrow_target_witness, "
                                   "hookstride_data.custom_target_publication_witness IMMEDIATE")
            self.assertIn("Custom legacy reconciliation differs", str(error.exception))
            period.refresh_from_db()
            old.refresh_from_db()
            self.assertIsNone(period.starts_at)
            self.assertIsNone(old.consumed)
            self.assertTrue(legacy_intake_allowed(workspace))
            with connection.cursor() as cursor:
                cursor.execute("SELECT sealed_at,consumed "
                               "FROM hookstride_data.workspace_intake_grants "
                               "WHERE allocation_id=%s", (old.pk,))
                self.assertEqual(cursor.fetchone(), (None, 7))

        # Only this disposable test supplies a synthetic readiness stub.
        with patch(runtime_gate, return_value=True):
            activated = activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS wh_custom_paid_clock_target_witness, "
                           "wh_custom_escrow_target_witness, "
                           "hookstride_data.custom_target_publication_witness IMMEDIATE")
        period.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual(old.consumed, 7)
        self.assertEqual(period.ends_at-period.starts_at, timedelta(days=30))
        self.assertEqual(period.contract.retention_days,period.retention_days)
        with self.assertRaises(DatabaseError), transaction.atomic():
            WorkspaceEnterpriseContract.objects.filter(pk=period.contract_id).update(
                retention_days=7 if period.retention_days!=7 else 30,
            )
        self.assertEqual(activated.activation_digest, period.activation_digest)
        self.assertEqual(activated.activation_confirmed_at, period.starts_at)
        from apps.billing.plan_policy import (
            FEATURE_PLANS,
            auto_replay_plan_limits,
            plan_resource_limits,
            polling_consumer_group_limit,
        )
        from apps.billing.versioned_balance_api import balance_snapshot
        from apps.billing.workspace_entitlements import (
            can_invite,
            effective_resource_plan,
            workspace_plan_features,
            workspace_project_allowance,
        )

        self.assertEqual(effective_resource_plan(workspace),"custom")
        self.assertTrue(can_invite(workspace))
        self.assertEqual(workspace_project_allowance(workspace).limit,period.project_limit)
        self.assertEqual(
            workspace_project_allowance(
                workspace,environment=Project.Environment.TESTING,
            ).limit,period.project_limit,
        )
        self.assertEqual(workspace_plan_features(workspace)["retention_days"],period.retention_days)
        included=workspace_plan_features(workspace)["included"]
        self.assertEqual(
            included,{feature:"team" in plans for feature,plans in FEATURE_PLANS.items()},
        )
        for resource,suffix in (
            ("active_api_keys","ACTIVE_API_KEY_LIMIT"),
            ("active_destinations","ACTIVE_DESTINATION_LIMIT"),
            ("active_sources","ACTIVE_SOURCE_LIMIT"),
            ("active_routes","ACTIVE_ROUTE_LIMIT"),
            ("reference_bindings","REFERENCE_BINDING_LIMIT"),
            ("registration_keys","REGISTRATION_KEY_LIMIT"),
        ):
            limits=plan_resource_limits(resource,suffix)
            self.assertEqual(limits["custom"],limits["team"])
            if resource in {"active_sources","active_api_keys"}:
                self.assertIsNone(limits["custom"])
        self.assertEqual(auto_replay_plan_limits("custom"),auto_replay_plan_limits("team"))
        self.assertEqual(polling_consumer_group_limit("custom"),10)
        balance=balance_snapshot(workspace)
        self.assertEqual(balance["plan"],"custom")
        self.assertEqual(balance["project_limit"],period.project_limit)
        self.assertEqual(balance["balances"][0]["allocated"],period.credit_units)
        self.assertEqual(balance["balances"][0]["remaining"],period.credit_units)
        self.assertFalse(balance["runtime_available"])

        # Install the real sibling authority, not the earlier synthetic table,
        # and prove an active Custom grant blocks a new versioned lot.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute(Path("dataplane/event_plan_meter.sql").read_text())
            cursor.execute(
                "SELECT hookstride_data.event_plan_meter_conflicting_grant(%s)", (workspace,),
            )
            self.assertTrue(cursor.fetchone()[0])
        # Construct an otherwise valid paid source through the actual signed
        # quote, consent and mocked provider verification paths. The commercial
        # overlap gate is intentionally simulated only for this isolated attack
        # fixture; production checkout remains denied.
        EventPlanCheckoutPolicy.objects.create(
            plan_code="flex",revision=1,approval_reference="synthetic-overlap-test",
            approved_at=self.policy.approved_at,effective_from=self.policy.effective_from,
            effective_until=self.policy.effective_until,
            catalog_revision=self.policy.catalog_revision,terms_version="synthetic-flex-v2",
            settlement_currency="GHS",fx_source=self.policy.fx_source,
            tax_mode=self.policy.tax_mode,integration_identity=self.policy.integration_identity,
            runtime_manifest_digest="b"*64,
        )
        with (
            patch("apps.billing.event_plan_authority.event_plan_eligible", return_value=True),
            patch(event_checkout.RUNTIME,return_value=True),
            patch(event_checkout.RATE,return_value=RateObservation(Decimal("10"),timezone.now())),
            patch(event_checkout.INITIALIZE,side_effect=initialize),
        ):
            signed=event_checkout.EventPlanFixture.preview(self,"flex",25000).data["quote"]
            quote=event_checkout.EventPlanFixture.quote(self,token=signed)
            self.assertEqual(quote.status_code,201,quote.data)
            intent=self.client.post(
                self.prefix+"event-plans/payment-intent/",
                event_checkout.EventPlanFixture.accept(self,quote.data),
                format="json",secure=True,HTTP_IDEMPOTENCY_KEY="synthetic-competing-authority",
            )
            self.assertEqual(intent.status_code,201,intent.data)
            event_record=BillingRecord.objects.get(external_id=intent.data["reference"])
            payment=event_checkout.EventPlanFixture.verified_payment(self,event_record)
            with patch(event_checkout.VERIFY,return_value=payment):
                self.assertEqual(_reconcile_verified_payment(event_record.external_id),"succeeded")
        event_purchase=EventPlanPurchase.objects.get(record=event_record)
        self.assertIsNone(event_purchase.activated_at)
        with (
            self.assertRaisesMessage(DatabaseError, "event plan competing grant authority"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute("SET CONSTRAINTS wh_event_plan_purchase_same_db_commit, "
                           "wh_event_plan_legacy_activation_witness DEFERRED")
            event_purchase.activated_at=timezone.now()
            event_purchase.activation_digest=hashlib.sha256(event_purchase.pk.bytes).hexdigest()
            event_purchase.save(update_fields=["activated_at","activation_digest"])
            candidate={
                "lot_id":str(uuid4()),"workspace_id":str(workspace),
                "target_id":str(target),"purchase_id":str(event_purchase.pk),
                "kind":"flex","policy":event_purchase.payload_policy,
                "terms_sha256":event_purchase.quote.terms_digest,
                "runtime_manifest_digest":event_purchase.quote.policy.runtime_manifest_digest,
                "activation_digest":event_purchase.activation_digest,
                "allocated":event_purchase.credit_units,"consumed":0,
                "activated_at":event_purchase.activated_at.isoformat(),
            }
            cursor.execute(
                """SELECT hookstride_data.event_plan_meter_source_matches(
                   jsonb_populate_record(NULL::hookstride_data.event_plan_meter_lots,%s::jsonb))""",
                (json.dumps(candidate),),
            )
            self.assertTrue(cursor.fetchone()[0])
            cursor.execute(
                """INSERT INTO hookstride_data.event_plan_meter_lots
                   SELECT (jsonb_populate_record(
                     NULL::hookstride_data.event_plan_meter_lots,%s::jsonb)).*""",
                (json.dumps(candidate),),
            )
        event_purchase.refresh_from_db()
        self.assertIsNone(event_purchase.activated_at)
        self.assertIsNotNone(active_custom_period(workspace))
        self.assertTrue(paid_period_activation_confirmed(period))
        self.assertFalse(legacy_intake_allowed(workspace))
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomGoPeriodAllocation.objects.filter(pk=allocation.pk).update(
                seal_requested_at=timezone.now(), sealed_at=timezone.now(),
                consumed=0, project_usage={}, reconciled_at=timezone.now(),
            )
        self.assertFalse(legacy_intake_allowed(workspace))
        self.assertFalse(legacy_purchase_allowed(workspace))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT starts_at,ends_at,published_at,activation_digest,allocated,consumed "
                "FROM hookstride_data.custom_period_grants WHERE period_id=%s", (period.pk,),
            )
            self.assertEqual(cursor.fetchone(), (
                period.starts_at, period.ends_at, period.starts_at, period.activation_digest,
                period.credit_units, 0,
            ))
        with self.assertRaises(GoEscrowConflict):
            activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)

        # Historical source/target receipt remains valid after a later stop.
        with connection.cursor() as cursor:
            cursor.execute("UPDATE hookstride_data.custom_period_grants "
                           "SET sealed_at=clock_timestamp() WHERE period_id=%s", (period.pk,))
        type(period).objects.filter(pk=period.pk).update(revoked_at=timezone.now())
        period.refresh_from_db()
        self.assertTrue(paid_period_activation_confirmed(period))
