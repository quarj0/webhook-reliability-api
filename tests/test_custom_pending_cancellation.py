"""Disposable source proof for a full verified refund before any activation."""

import os
import subprocess
from decimal import Decimal
from pathlib import Path
from time import sleep
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase
from psycopg.conninfo import make_conninfo

from apps.billing.custom_checkout import reconcile_custom_refund
from apps.billing.custom_pending_cancellation import cancel_refunded_pending_custom
from apps.billing.custom_periods import pending_custom_period
from apps.billing.custom_runtime import reserve_pending_custom_period
from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import CustomPendingCancellation
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord, BillingRefund
from tests import test_custom_checkout_authority as checkout
from tests.test_billing_payment_intents import initialize


@checkout.CONFIG
@skipUnless(
    os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires real Go fixture"
)
class CustomPendingCancellationTests(TransactionTestCase):
    setUp = checkout.CustomCheckoutAuthorityTests.setUp
    preview = checkout.CustomCheckoutAuthorityTests.preview
    quote = checkout.CustomCheckoutAuthorityTests.quote
    accepted = checkout.CustomCheckoutAuthorityTests.accepted
    intent = checkout.CustomCheckoutAuthorityTests.intent
    provider_verification = checkout.CustomCheckoutAuthorityTests.provider_verification

    def tearDown(self):
        cfg = connection.settings_dict
        self.assertEqual(
            (cfg["HOST"], cfg["NAME"]), ("127.0.0.1", "test_hookstride_source_test")
        )
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
        # TransactionTestCase flush uses TRUNCATE inside the disposable DB;
        # actual source cancellation receipt cannot be DELETEd.
        super().tearDown()

    def prepare(self, rate):
        cfg = connection.settings_dict
        self.assertEqual(
            (cfg["HOST"], cfg["NAME"]), ("127.0.0.1", "test_hookstride_source_test")
        )
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        binary = os.environ["HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"]
        dsn = make_conninfo(
            host=cfg["HOST"],
            port=cfg["PORT"],
            dbname=cfg["NAME"],
            user=cfg["USER"],
            password=cfg["PASSWORD"],
            sslmode="disable",
        )
        subprocess.run(
            [binary, "init-schema"],
            check=True,
            timeout=20,
            capture_output=True,
            env={"PATH": os.defpath, "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn},
        )
        with connection.cursor() as cursor:
            cursor.execute(Path("dataplane/custom_period_foundation.sql").read_text())
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
            )
            target = cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,config_expires_at) "
                "VALUES(%s,clock_timestamp()+interval '5 minutes')",
                (self.project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                (self.project.pk, self.project.account_id),
            )
        rate.return_value = RateObservation(Decimal("10"), self.now)
        q = self.quote()
        self.assertEqual(q.status_code, 201)
        self.assertEqual(self.intent(q.data).status_code, 201)
        charge = BillingRecord.objects.get()
        with patch(checkout.VERIFY, return_value=self.provider_verification(charge)):
            self.assertEqual(
                _reconcile_verified_payment(charge.external_id), "succeeded"
            )
        pending = pending_custom_period(self.project.account_id)
        self.assertIsNotNone(pending)
        return target, charge, pending

    def refund(self, charge, *, full):
        # Synthetic provider-confirmed source record; no payment API call.
        refund = BillingRefund.objects.create(
            billing_record=charge,
            provider_refund_id=str(uuid4()),
            currency=charge.currency,
            amount_minor=charge.amount_minor if full else charge.amount_minor // 2,
            status=BillingRefund.Status.PROCESSED,
        )
        with transaction.atomic():
            reconcile_custom_refund(charge, refund, full=full)
        refund.refresh_from_db()
        self.assertTrue(refund.reconciled)
        self.assertTrue(refund.requires_review)
        return refund

    @patch(checkout.RUNTIME, return_value=True)
    @patch(checkout.INITIALIZE, side_effect=initialize)
    @patch(checkout.RATE)
    def test_full_pending_refund_cancels_exact_reservation_without_target_settlement(
        self, rate, provider, runtime
    ):
        target, charge, pending = self.prepare(rate)
        workspace = self.project.account_id
        allocation = reserve_pending_custom_period(
            workspace_id=workspace, period_id=pending.pk, target_id=target
        )
        refund = self.refund(charge, full=True)
        with self.assertRaises(GoEscrowConflict):
            cancel_refunded_pending_custom(
                workspace_id=workspace,
                period_id=pending.pk,
                target_id=target,
                refund_id=uuid4(),
            )
        with (
            self.assertRaises(DatabaseError),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "UPDATE public.billing_customgoperiodallocation "
                "SET cancelled_at=clock_timestamp() WHERE period_id=%s",
                (pending.pk,),
            )
        with (
            self.assertRaises(DatabaseError),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "INSERT INTO public.billing_custompendingcancellation "
                "(period_id,workspace_id,refund_id,target_id,terms_digest,runtime_manifest_digest,"
                "cancelled_at) VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())",
                (
                    pending.pk,
                    workspace,
                    refund.pk,
                    target,
                    allocation.terms_digest,
                    allocation.runtime_manifest_digest,
                ),
            )
        result = cancel_refunded_pending_custom(
            workspace_id=workspace,
            period_id=pending.pk,
            target_id=target,
            refund_id=refund.pk,
        )
        repeat = cancel_refunded_pending_custom(
            workspace_id=workspace,
            period_id=pending.pk,
            target_id=target,
            refund_id=refund.pk,
        )
        self.assertEqual(result.cancelled_at, repeat.cancelled_at)
        allocation.refresh_from_db()
        self.assertEqual(allocation.cancelled_at, result.cancelled_at)
        self.assertIsNone(allocation.consumed)
        self.assertIsNone(allocation.reconciled_at)
        refund.refresh_from_db()
        self.assertTrue(refund.entitlement_adjusted)
        self.assertFalse(refund.requires_review)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM hookstride_data.custom_period_grants")
            self.assertEqual(cursor.fetchone()[0], 0)
        # A legitimate fresh quote can be reserved after exact cancellation
        # without treating the old refund as any purchased credit.
        sleep(1.1)
        q = self.quote()
        self.assertEqual(q.status_code, 201)
        self.assertEqual(
            self.intent(q.data, key="second-after-full-refund").status_code, 201
        )
        second = BillingRecord.objects.exclude(pk=charge.pk).get()
        with patch(checkout.VERIFY, return_value=self.provider_verification(second)):
            self.assertEqual(
                _reconcile_verified_payment(second.external_id), "succeeded"
            )
        now_pending = pending_custom_period(workspace)
        self.assertNotEqual(now_pending.pk, pending.pk)
        new_allocation = reserve_pending_custom_period(
            workspace_id=workspace,
            period_id=now_pending.pk,
            target_id=target,
        )
        self.assertIsNone(new_allocation.cancelled_at)
        self.assertIsNone(new_allocation.activation_confirmed_at)
        self.assertEqual(CustomPendingCancellation.objects.count(), 1)

    @patch(checkout.RUNTIME, return_value=True)
    @patch(checkout.INITIALIZE, side_effect=initialize)
    @patch(checkout.RATE)
    def test_partial_pending_refund_is_not_cancellation(self, rate, provider, runtime):
        target, charge, pending = self.prepare(rate)
        workspace = self.project.account_id
        allocation = reserve_pending_custom_period(
            workspace_id=workspace, period_id=pending.pk, target_id=target
        )
        refund = self.refund(charge, full=False)
        with self.assertRaises(GoEscrowConflict):
            cancel_refunded_pending_custom(
                workspace_id=workspace,
                period_id=pending.pk,
                target_id=target,
                refund_id=refund.pk,
            )
        allocation.refresh_from_db()
        refund.refresh_from_db()
        self.assertIsNone(allocation.cancelled_at)
        self.assertTrue(refund.requires_review)
        self.assertFalse(CustomPendingCancellation.objects.exists())
