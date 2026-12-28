"""Signed Paystack refund handling and project-isolated entitlement reconciliation."""

import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event as ThreadEvent
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.signatures import verify_paystack_signature
from apps.controlplane.models import BillingRecord, BillingRefund
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project


def signed_header(raw, secret, timestamp):
    sig = hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha512
    ).hexdigest()
    return f"t={timestamp},v1=whk_test:{sig}"


class PaystackSignatureTests(TestCase):
    @patch("apps.billing.signatures.time.time", return_value=1_800_000_000)
    def test_modern_timestamped_signature_and_multiple_versions(self, _clock):
        raw = b'{"event":"charge.success"}'
        now = int(time.time())
        good = signed_header(raw, "whsec_example", now)
        self.assertTrue(verify_paystack_signature(
            raw, {"paystack-signature": "v1=whk_old:" + "0" * 128 + "," + good},
            webhook_secret="whsec_example", legacy_secret="sk_test_key",
        ))
        self.assertFalse(verify_paystack_signature(
            raw + b" ", {"paystack-signature": good}, webhook_secret="whsec_example",
        ))
        for offset in (-300, 300):
            self.assertTrue(verify_paystack_signature(
                raw, {"paystack-signature": signed_header(raw, "whsec_example", now + offset)},
                webhook_secret="whsec_example",
            ))
        self.assertFalse(verify_paystack_signature(
            raw, {"paystack-signature": signed_header(raw, "whsec_example", now - 301)},
            webhook_secret="whsec_example",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"paystack-signature": signed_header(raw, "whsec_example", now + 301)},
            webhook_secret="whsec_example",
        ))

    def test_legacy_fallback_and_invalid_new_header_cannot_downgrade(self):
        raw = b'{"event":"ping"}'
        legacy = hmac.new(b"sk_test_key", raw, hashlib.sha512).hexdigest()
        self.assertTrue(verify_paystack_signature(
            raw, {"x-paystack-signature": legacy},
            webhook_secret="whsec_example", legacy_secret="sk_test_key",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"x-paystack-signature": legacy, "paystack-signature": "invalid"},
            webhook_secret="whsec_example", legacy_secret="sk_test_key",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"x-paystack-signature": legacy}, webhook_secret="whsec_example",
        ))


@override_settings(PAYSTACK_SECRET_KEY="sk_test_fake", PAYSTACK_WEBHOOK_SECRET="whsec_example")
class RefundWebhookTests(TestCase):
    @patch("apps.billing.tasks.process_paystack_refund.delay")
    def test_signed_refund_webhook_is_queued_and_ping_acknowledged(self, task):
        raw = json.dumps({"event": "refund.processed", "data": {
            "transaction_reference": "whr_test_charge", "refund_reference": None,
            "amount": "3000", "currency": "GHS",
        }}).encode()
        response = self.client.post(
            "/billing/webhooks/paystack/", raw, content_type="application/json",
            HTTP_PAYSTACK_SIGNATURE=signed_header(raw, "whsec_example", int(time.time())),
        )
        self.assertEqual(response.status_code, 200)
        task.assert_called_once_with("whr_test_charge", "", "3000", "GHS")

        raw_ping = b'{"event":"ping","data":{}}'
        response = self.client.post(
            "/billing/webhooks/paystack/", raw_ping, content_type="application/json",
            HTTP_PAYSTACK_SIGNATURE=signed_header(raw_ping, "whsec_example", int(time.time())),
        )
        self.assertEqual(response.status_code, 200)

    @patch("apps.billing.tasks.process_paystack_refund.delay")
    def test_bad_signature_never_queues_refund(self, task):
        raw = b'{"event":"refund.processed","data":{}}'
        response = self.client.post(
            "/billing/webhooks/paystack/", raw, content_type="application/json",
            HTTP_PAYSTACK_SIGNATURE="t=1,v1=whk_test:" + "0" * 128,
        )
        self.assertEqual(response.status_code, 401)
        task.assert_not_called()


class RefundReconciliationTests(TestCase):
    def setUp(self):
        verified_user(email="refund-owner@example.com", workspace_name="Refund test")
        self.project = Project.objects.get()
        self.subscription = self.project.subscription
        self.subscription.provider = "direct"
        self.subscription.plan_code = "flex"
        self.subscription.status = "active"
        self.subscription.metadata = {"flex_credits": 10000}
        self.subscription.save(update_fields=["provider", "plan_code", "status", "metadata"])
        self.project.monthly_event_quota = None
        self.project.save(update_fields=["monthly_event_quota"])
        self.record = BillingRecord.objects.create(
            subscription=self.subscription,
            provider="direct",
            external_id="whr_refund_purchase",
            plan_code="flex",
            amount_minor=3000,
            currency="GHS",
            credits_granted=10000,
            status="succeeded",
            occurred_at=timezone.now(),
        )
        self.provider_status = "processed"
        self.refund_amount = 3000

    def provider(self, path, **_kwargs):
        if path.startswith("/transaction/verify/"):
            return {
                "id": 12345, "reference": self.record.external_id,
                "amount": 3000, "currency": "GHS", "status": "reversed",
            }
        if path == "/refund?transaction=12345":
            return [{
                "id": 98765, "transaction": 12345, "reference": "refund_12345",
                "amount": self.refund_amount, "currency": "GHS",
                "status": self.provider_status,
            }]
        raise AssertionError("Unexpected provider lookup: " + path)

    def reconcile(self, amount=3000):
        return reconcile_paystack_refund(
            reference=self.record.external_id, refund_reference="",
            amount_minor=amount, currency="GHS",
        )

    @patch("apps.billing.views._paystack")
    def test_full_unused_flex_refund_deducts_once_and_is_project_scoped(self, paystack):
        paystack.side_effect = self.provider
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            self.assertEqual(self.reconcile(), "processed")
            self.assertEqual(self.reconcile(), "already")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.project.refresh_from_db()
        self.assertEqual(self.record.status, "refunded")
        self.assertEqual(self.subscription.plan_code, "free")
        self.assertEqual(self.subscription.metadata["flex_credits"], 0)
        self.assertEqual(self.project.monthly_event_quota, 1000)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.entitlement_adjusted)
        self.assertFalse(refund.requires_review)
        self.assertEqual(refund.billing_record_id, self.record.pk)

    @patch("apps.billing.views._paystack")
    def test_pending_and_failed_refunds_do_not_change_credits(self, paystack):
        paystack.side_effect = self.provider
        self.provider_status = "pending"
        self.assertEqual(self.reconcile(), "pending")
        self.provider_status = "failed"
        self.assertEqual(self.reconcile(), "failed")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(self.record.status, "succeeded")
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertFalse(BillingRefund.objects.get().entitlement_adjusted)

    @patch("apps.billing.refunds.Event.objects.filter")
    @patch("apps.billing.views._paystack")
    def test_accepted_events_prevent_automatic_credit_revocation(self, paystack, events):
        paystack.side_effect = self.provider
        events.return_value.exists.return_value = True
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._plan_catalog")
    @patch("apps.billing.views._paystack")
    def test_flex_refund_uses_original_grant_after_catalog_changes(
        self, paystack, plan_catalog
    ):
        paystack.side_effect = self.provider
        plan_catalog.return_value = {
            "flex": {
                "credits_per_purchase": 20000,
                "amount_minor": 6000,
                "currency": "GHS",
            },
        }
        self.subscription.metadata = {"flex_credits": 30000}
        self.subscription.save(update_fields=["metadata"])
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 20000)
        self.assertEqual(self.subscription.plan_code, "flex")
        self.assertTrue(BillingRefund.objects.get().entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_historical_purchase_without_grant_snapshot_requires_review(self, paystack):
        paystack.side_effect = self.provider
        self.record.credits_granted = None
        self.record.save(update_fields=["credits_granted"])
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_multiple_provider_refunds_are_recorded_and_reviewed(self, paystack):
        def provider_with_multiple_refunds(path, **kwargs):
            if path == "/refund?transaction=12345":
                return [
                    {
                        "id": 123, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "failed",
                    },
                    {
                        "id": 456, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "processed",
                    },
                ]
            return self.provider(path, **kwargs)

        paystack.side_effect = provider_with_multiple_refunds
        self.assertEqual(self.reconcile(), "ambiguous")
        self.assertEqual(self.reconcile(), "ambiguous")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(self.record.status, "refunded")
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(BillingRefund.objects.count(), 2)
        self.assertTrue(
            all(refund.requires_review for refund in BillingRefund.objects.all())
        )

    @patch("apps.billing.views._paystack")
    def test_partial_processed_refund_requires_review(self, paystack):
        paystack.side_effect = self.provider
        self.refund_amount = 1000
        self.assertEqual(self.reconcile(amount=1000), "processed")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(self.record.status, "succeeded")
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_newer_purchase_does_not_get_its_credits_revoked(self, paystack):
        paystack.side_effect = self.provider
        BillingRecord.objects.create(
            subscription=self.subscription, provider="direct",
            external_id="whr_newer_purchase", plan_code="flex", amount_minor=3000,
            currency="GHS", status="succeeded",
            occurred_at=timezone.now() + timedelta(seconds=1),
        )
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_refund_before_charge_confirmation_never_deducts_old_credits(self, paystack):
        paystack.side_effect = self.provider
        self.record.status = "pending"
        self.record.save(update_fields=["status"])
        self.assertEqual(self.reconcile(), "processed")
        self.assertEqual(self.reconcile(), "already")
        self.subscription.refresh_from_db()
        self.record.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(self.record.status, "refunded")
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.reconciled)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_unverified_refund_prevents_late_payment_settlement(self, paystack):
        paystack.side_effect = self.provider
        self.record.status = BillingRecord.Status.UNVERIFIED
        self.record.save(update_fields=["status"])
        self.assertEqual(self.reconcile(), "processed")
        self.assertEqual(self.reconcile(), "already")
        self.subscription.refresh_from_db()
        self.record.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(self.record.status, "refunded")
        from apps.billing.views import _reconcile_verified_payment

        self.assertEqual(_reconcile_verified_payment(self.record.external_id), "conflict")
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.reconciled)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_team_renewal_refund_preserves_earlier_prepaid_period(self, paystack):
        paystack.side_effect = self.provider
        self.subscription.plan_code = "team"
        self.subscription.current_period_end = timezone.now() + timedelta(days=45)
        self.subscription.metadata = {}
        self.subscription.save(update_fields=["plan_code", "current_period_end", "metadata"])
        self.project.monthly_event_quota = 100000
        self.project.save(update_fields=["monthly_event_quota"])
        self.record.plan_code = "team"
        self.record.amount_minor = 9900
        self.record.save(update_fields=["plan_code", "amount_minor"])
        self.refund_amount = 9900
        BillingRecord.objects.create(
            subscription=self.subscription, provider="direct",
            external_id="whr_prior_team_period", plan_code="team",
            amount_minor=9900, currency="GHS", status="succeeded",
            occurred_at=timezone.now() - timedelta(days=15),
        )

        def team_provider(path, **kwargs):
            response = self.provider(path, **kwargs)
            if path.startswith("/transaction/verify/"):
                response["amount"] = 9900
            return response

        paystack.side_effect = team_provider
        self.assertEqual(self.reconcile(amount=9900), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.plan_code, "team")
        self.assertIsNotNone(self.subscription.current_period_end)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_ambiguous_processed_refund_prevents_late_payment_settlement(self, paystack):
        from apps.billing.views import _reconcile_verified_payment

        self.record.status = BillingRecord.Status.PENDING
        self.record.save(update_fields=["status"])

        def provider_with_multiple_refunds(path, **kwargs):
            if path == "/refund?transaction=12345":
                return [
                    {
                        "id": 11, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "failed",
                    },
                    {
                        "id": 12, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "processed",
                    },
                ]
            return self.provider(path, **kwargs)

        paystack.side_effect = provider_with_multiple_refunds
        self.assertEqual(self.reconcile(), "ambiguous")
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, BillingRecord.Status.REFUNDED)
        self.assertEqual(
            _reconcile_verified_payment(self.record.external_id), "conflict"
        )
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(BillingRefund.objects.count(), 2)
        self.assertTrue(
            all(refund.requires_review for refund in BillingRefund.objects.all())
        )

    @patch("apps.billing.views._paystack")
    def test_ambiguous_refund_fences_unverified_purchase(self, paystack):
        from apps.billing.views import _reconcile_verified_payment

        self.record.status = BillingRecord.Status.UNVERIFIED
        self.record.save(update_fields=["status"])

        def provider_with_multiple_refunds(path, **kwargs):
            if path == "/refund?transaction=12345":
                return [
                    {
                        "id": 11, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "failed",
                    },
                    {
                        "id": 12, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "processed",
                    },
                ]
            return self.provider(path, **kwargs)

        paystack.side_effect = provider_with_multiple_refunds
        self.assertEqual(self.reconcile(), "ambiguous")
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, BillingRecord.Status.REFUNDED)
        self.assertEqual(
            _reconcile_verified_payment(self.record.external_id), "conflict"
        )
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(BillingRefund.objects.count(), 2)
        self.assertTrue(
            all(refund.requires_review for refund in BillingRefund.objects.all())
        )

    @patch("apps.billing.views._paystack")
    def test_unknown_transaction_never_queries_provider_or_another_project(self, paystack):
        result = reconcile_paystack_refund(
            reference="whr_other_project", refund_reference="", amount_minor=3000,
            currency="GHS",
        )
        self.assertEqual(result, "unknown")
        paystack.assert_not_called()


class RefundIntakeConcurrencyTests(TransactionTestCase):
    def test_workspace_refund_cannot_race_sibling_flex_intake(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks.")
        from apps.billing.workspace_entitlements import lock_workspace
        from apps.webhooks.usage import consume_event_quota, workspace_entitlement

        RefundReconciliationTests.setUp(self)
        sibling = Project.objects.create(
            account=self.project.account, name="Sibling", slug="sibling",
        )
        intake_read = ThreadEvent()
        release_intake = ThreadEvent()
        refund_lock_attempted = ThreadEvent()

        def pause_after_read(project):
            entitlement = workspace_entitlement(project)
            intake_read.set()
            if not release_intake.wait(10):
                raise RuntimeError("Timed out waiting for refund worker.")
            return entitlement

        def observed_lock(account_id):
            refund_lock_attempted.set()
            return lock_workspace(account_id)

        def intake():
            close_old_connections()
            try:
                consume_event_quota(Project.objects.get(pk=sibling.pk))
            finally:
                close_old_connections()

        def refund():
            close_old_connections()
            try:
                return RefundReconciliationTests.reconcile(self)
            finally:
                close_old_connections()

        with (
            patch("apps.billing.views._paystack", side_effect=self.provider),
            patch("apps.webhooks.usage.workspace_entitlement", side_effect=pause_after_read),
            patch("apps.billing.refunds.lock_workspace", side_effect=observed_lock),
            ThreadPoolExecutor(2) as pool,
        ):
            pending_intake = pool.submit(intake)
            try:
                self.assertTrue(intake_read.wait(10))
                pending_refund = pool.submit(refund)
                self.assertTrue(refund_lock_attempted.wait(10))
            finally:
                release_intake.set()
            pending_intake.result(timeout=10)
            self.assertEqual(pending_refund.result(timeout=10), "processed")
        self.subscription.refresh_from_db()
        self.record.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 9999)
        self.assertEqual(self.record.status, "refunded")
        self.assertTrue(BillingRefund.objects.get().requires_review)

    provider = RefundReconciliationTests.provider
