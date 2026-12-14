from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.purchase_terms import snapshot_plan
from apps.billing.tasks import reconcile_unresolved_payments
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord, ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.models import Account
from config.billing_catalog import catalog_defaults


@override_settings(PAYSTACK_SECRET_KEY="sk_test_fixture")
class ProviderPaymentStatusTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Payment fixture", slug="payment-fixture")
        self.project = create_project(account_id=account.pk, name="Primary", slug="primary")
        self.record = BillingRecord.objects.create(
            subscription=self.project.subscription, provider="direct",
            external_id="whr_provider_status_fixture", plan_code="flex",
            amount_minor=3000, currency="GHS", status="unverified",
            occurred_at=timezone.now(),
            reserved_plan=snapshot_plan(catalog_defaults(revised=True)[1]["flex"]),
        )
        BillingRecord.objects.filter(pk=self.record.pk).update(
            created_at=timezone.now() - timedelta(minutes=3),
        )

    def reply(self, status):
        return {
            "reference": self.record.external_id, "status": status,
            "amount": self.record.amount_minor, "currency": self.record.currency,
        }

    @patch("apps.billing.views._paystack")
    def test_only_verified_pending_becomes_pending(self, provider):
        provider.return_value = self.reply("pending")
        self.assertEqual(_reconcile_verified_payment(self.record.external_id), "unpaid")
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, "pending")
        provider.return_value = self.reply("success")
        self.assertEqual(_reconcile_verified_payment(self.record.external_id), "succeeded")
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, "succeeded")
        self.assertEqual(_reconcile_verified_payment(self.record.external_id), "already")
        self.assertEqual(ProjectSubscription.objects.get(
            project=self.project,
        ).metadata["flex_credits"], 25000)

    @patch("apps.billing.views._paystack", side_effect=ValueError)
    def test_unknown_provider_outcome_is_not_mislabeled_pending(self, provider):
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, "unverified")
        self.assertIsNotNone(self.record.next_verification_at)
        self.assertEqual(reconcile_unresolved_payments(), 0)
        BillingRecord.objects.filter(pk=self.record.pk).update(
            next_verification_at=timezone.now() - timedelta(seconds=1),
        )
        provider.side_effect = None
        provider.return_value = self.reply("failed")
        self.assertEqual(reconcile_unresolved_payments(), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, "failed")
        self.assertEqual(provider.call_count, 2)
        self.assertTrue(all(call.args[0].startswith("/transaction/verify/")
                            for call in provider.call_args_list))
