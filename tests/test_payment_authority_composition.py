"""Cross-flow guards with synthetic providers and no payment side effects."""

from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from rest_framework.exceptions import ValidationError

from apps.billing.commercial_offers import reserve_consented_charge
from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord
from tests import test_billing_payment_intents as intents
from tests import test_versioned_commercial_offers as offers


@intents.CONFIG
class PaymentAuthorityCompositionTests(TestCase):
    def setUp(self):
        patcher = patch.dict("os.environ", {"BILLING_PLANS_JSON": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.actor, self.project, self.client = offers.fixture()

    def commercial_consent(self):
        offers.create_offer()
        quote = offers.create_quote(self.client, self.project)
        offers.consent(self.client, self.project, quote)
        return quote

    def reserve(self, quote):
        return reserve_consented_charge(
            self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token,
        )

    def create_intent(self):
        return self.client.post(
            intents.url_for(self.project),
            intents.FLEX,
            format="json",
            secure=True,
            HTTP_IDEMPOTENCY_KEY="composition-check",
        )

    def test_pending_commercial_charge_blocks_intent_and_legacy_checkout(self):
        record = self.reserve(self.commercial_consent())
        with (
            patch(intents.API_PROVIDER, side_effect=AssertionError) as intent_provider,
            patch(offers.PAYSTACK, side_effect=AssertionError) as legacy_provider,
        ):
            self.assertEqual(self.create_intent().status_code, 409)
            response = self.client.post(
                reverse("control-billing-flex-checkout", args=[self.project.pk]),
                {
                    "plan_code": "flex",
                    "flex_bundles": 1,
                    "expected_plan_amount_minor": 800,
                    "expected_plan_currency": "GHS",
                    "expected_flex_credits": 500,
                },
                format="json",
                secure=True,
            )
            self.assertEqual(response.status_code, 400)
            intent_provider.assert_not_called()
            legacy_provider.assert_not_called()
        self.assertEqual(BillingRecord.objects.count(), 1)
        record.refresh_from_db()
        self.assertIsNone(record.credits_granted)

    def test_pending_intent_blocks_consented_commercial_reservation(self):
        quote = self.commercial_consent()
        with patch(intents.API_PROVIDER, side_effect=intents.initialize) as provider:
            self.assertEqual(self.create_intent().status_code, 201)
            with self.assertRaises(ValidationError):
                self.reserve(quote)
            provider.assert_called_once()
        self.assertEqual(BillingRecord.objects.count(), 1)
        self.assertIsNone(BillingRecord.objects.get().credits_granted)

    def test_changed_integration_refuses_commercial_verify_and_refund_before_io(self):
        record = self.reserve(self.commercial_consent())
        with (
            self.settings(PAYSTACK_SECRET_KEY="different-disposable-integration"),
            patch(offers.PAYSTACK, side_effect=AssertionError) as provider,
        ):
            self.assertEqual(_reconcile_verified_payment(record.external_id), "conflict")
            self.assertEqual(
                reconcile_paystack_refund(
                    reference=record.external_id,
                    refund_reference="synthetic-refund",
                    amount_minor=record.amount_minor,
                    currency=record.currency,
                ),
                "mismatch",
            )
            provider.assert_not_called()
        record.refresh_from_db()
        self.assertIsNone(record.credits_granted)
        self.assertEqual(record.status, BillingRecord.Status.UNVERIFIED)
