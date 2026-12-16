from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.purchase_terms import snapshot_plan
from apps.billing.renewal import (
    checkout_integration_identity,
    note_unissued_checkout,
    unresolved_payments_block_renewal,
)
from apps.billing.tasks import reconcile_unresolved_payments
from apps.billing.views import PaystackReferenceNotFound
from apps.controlplane.models import BillingRecord, ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.models import Account
from config.billing_catalog import catalog_defaults


@override_settings(
    PAYSTACK_SECRET_KEY="sk_test_synthetic",
    HOOKSTRIDE_DIRECT_PLANS=catalog_defaults()[1],
    HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=False,
)
class AutomaticPaymentReconciliationTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Billing", slug="billing-reconcile")
        self.project = create_project(account_id=account.pk, name="Primary", slug="primary")
        self.record = BillingRecord.objects.create(
            subscription=self.project.subscription, provider="direct",
            external_id="whr_synthetic_automatic", plan_code="flex",
            amount_minor=3000, currency="GHS", status="unverified", occurred_at=timezone.now(),
        )

    def payment(self, status):
        return {
            "reference": self.record.external_id, "amount": 3000,
            "currency": "GHS", "status": status,
        }

    def due(self):
        BillingRecord.objects.filter(pk=self.record.pk).update(
            next_verification_at=timezone.now() - timedelta(seconds=1),
        )

    @patch("apps.billing.views._paystack")
    def test_automatic_verification_and_exactly_once_credit(self, provider):
        # A newly reserved revised purchase must retain its larger immutable grant
        # even though the currently configured catalog is the legacy one.
        self.record.reserved_plan = snapshot_plan(catalog_defaults(revised=True)[1]["flex"])
        self.record.save(update_fields=["reserved_plan"])
        self.assertEqual(self.record.customer_status, "unverified")
        provider.side_effect = ValueError("Unavailable")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.customer_status, "unverified")
        self.assertEqual(reconcile_unresolved_payments(), 0)
        self.due()
        provider.side_effect = None
        provider.return_value = self.payment("processing")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.customer_status, "pending")
        self.due()
        provider.return_value = self.payment("success")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.customer_status, "succeeded")
        self.due()
        self.assertEqual(reconcile_unresolved_payments(), 0)
        subscription = ProjectSubscription.objects.get(project=self.project)
        self.assertEqual(subscription.metadata["flex_credits"], 25000)
        self.assertEqual(provider.call_count, 3)
        for call in provider.call_args_list:
            self.assertEqual(call.args, ("/transaction/verify/" + self.record.external_id,))
            self.assertEqual(call.kwargs, {})

    @patch("apps.billing.views._paystack")
    def test_failed_provider_payment_never_grants_credits(self, provider):
        provider.return_value = self.payment("failed")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.customer_status, "failed")
        self.due()
        self.assertEqual(reconcile_unresolved_payments(), 0)
        self.project.subscription.refresh_from_db()
        self.assertEqual(self.project.subscription.plan_code, "free")

    @patch("apps.billing.views._paystack")
    def test_historical_local_failure_stays_eligible_until_success(self, provider):
        self.record.status = BillingRecord.Status.FAILED
        self.record.save(update_fields=["status"])
        for state in ("pending", "processing", "ongoing", "queued"):
            self.due()
            provider.return_value = self.payment(state)
            self.assertEqual(reconcile_unresolved_payments(), 1)
            self.record.refresh_from_db()
            self.assertEqual(self.record.status, BillingRecord.Status.PENDING)
            self.assertEqual(self.record.customer_status, "pending")
        self.due()
        provider.return_value = self.payment("success")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, BillingRecord.Status.SUCCEEDED)
        self.due()
        self.assertEqual(reconcile_unresolved_payments(), 0)
        self.project.subscription.refresh_from_db()
        # An unsnapshotted historical payment retains the legacy quantity.
        self.assertEqual(self.project.subscription.metadata["flex_credits"], 10000)

    @patch("apps.billing.views._paystack")
    def test_missing_unissued_checkout_releases_only_renewal_fence(self, provider):
        subscription = self.project.subscription
        identity = checkout_integration_identity()
        note_unissued_checkout(self.record.external_id, identity)
        provider.side_effect = PaystackReferenceNotFound("absent")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.assertTrue(unresolved_payments_block_renewal(subscription))

        BillingRecord.objects.filter(pk=self.record.pk).update(
            created_at=timezone.now() - timedelta(hours=2),
        )
        self.due()
        provider.side_effect = ValueError("network unavailable")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.assertTrue(unresolved_payments_block_renewal(subscription))

        self.due()
        provider.side_effect = PaystackReferenceNotFound("absent")
        with override_settings(PAYSTACK_SECRET_KEY="sk_test_other_integration"):
            self.assertEqual(reconcile_unresolved_payments(), 1)
            self.assertTrue(unresolved_payments_block_renewal(subscription))

        self.due()
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertIsNotNone(self.record.checkout_absent_at)
        self.assertEqual(self.record.customer_status, "unverified")
        self.assertEqual(self.record.status, BillingRecord.Status.UNVERIFIED)
        self.assertFalse(unresolved_payments_block_renewal(subscription))
        with override_settings(PAYSTACK_SECRET_KEY="sk_test_other_integration"):
            self.assertTrue(unresolved_payments_block_renewal(subscription))

        self.due()
        provider.side_effect = None
        provider.return_value = self.payment("processing")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.checkout_absent_at)
        self.assertTrue(unresolved_payments_block_renewal(subscription))

    @patch("apps.billing.views._paystack")
    def test_missing_reference_without_unissued_evidence_remains_fenced(self, provider):
        BillingRecord.objects.filter(pk=self.record.pk).update(
            created_at=timezone.now() - timedelta(hours=2),
        )
        provider.side_effect = PaystackReferenceNotFound("absent")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.checkout_absent_at)
        self.assertTrue(unresolved_payments_block_renewal(self.project.subscription))
