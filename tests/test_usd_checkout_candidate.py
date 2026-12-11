from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord, UsdCheckoutQuote
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project


class CheckoutFixture:
    def setUp(self):
        cache.clear()
        verified_user(email="quote-owner@example.com", workspace_name="Customer")
        self.owner = get_user_model().objects.get(email="quote-owner@example.com")
        self.project = Project.objects.get(account__name="Customer")
        self.client = APIClient()
        self.client.force_authenticate(user=self.owner)
        self.base = f"/control/v1/projects/{self.project.pk}/billing/"
        self.observation = RateObservation(Decimal("12.50"), timezone.now())

    def quote(self, code="flex", bundles=1):
        with patch("apps.billing.usd_checkout_api.observed_rate", return_value=self.observation):
            return self.client.post(
                self.base + "usd-quote/",
                {"plan_code": code, "flex_bundles": bundles},
                format="json",
            )

    def confirm(self, quote):
        return self.client.post(
            self.base + "usd-checkout/", {"quote_id": quote.data["quote_id"]}, format="json",
        )



class UsdCheckoutCandidateTests(CheckoutFixture, TestCase):
    @override_settings(HOOKSTRIDE_CHECKOUT_MODE="legacy")
    def test_legacy_has_no_public_usd_offers(self):
        self.assertEqual(self.client.get("/api/v1/billing/usd-offers/").status_code, 404)

    @override_settings(
        HOOKSTRIDE_CHECKOUT_MODE="usd", HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
        PAYSTACK_SECRET_KEY="sk_live_synthetic_only",
    )
    def test_live_public_usd_offers_make_no_provider_calls(self):
        self.client.force_authenticate(user=None)
        with (
            patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}),
            self.settings(
                CONTROL_DEFAULT_EVENT_QUOTA=50_000,
                HOOKSTRIDE_FREE_PLAN={
                    "code": "free", "monthly_event_quota": 1_000, "currency": "GHS",
                },
                HOOKSTRIDE_DIRECT_PLANS={
                    "flex": {
                        "amount_minor": 3000, "currency": "GHS", "billing_kind": "credits",
                        "credits_per_purchase": 25_000, "monthly_event_quota": None,
                    },
                    "team": {
                        "amount_minor": 19900, "currency": "GHS", "billing_kind": "period",
                        "credits_per_purchase": 0, "monthly_event_quota": 250_000,
                    },
                },
            ),
            patch("apps.billing.usd_checkout_api.observed_rate") as rates,
            patch("apps.billing.usd_checkout_api._paystack") as provider,
        ):
            response = self.client.get("/api/v1/billing/usd-offers/")
            rates.assert_not_called()
            provider.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.data, {
            "schema_version": 1, "list_currency": "USD", "settlement_currency": "GHS",
            "free": {"monthly_event_quota": 50_000},
            "flex": {
                "first_bundle_minor": 299, "additional_bundle_minor": 300,
                "credits_per_bundle": 25_000,
            },
            "team": {"amount_minor": 1699, "period_days": 30, "event_quota": 250_000},
        })
        self.assertFalse(UsdCheckoutQuote.objects.exists())
        self.assertFalse(BillingRecord.objects.exists())

    @override_settings(HOOKSTRIDE_CHECKOUT_MODE="legacy")
    def test_default_is_inert(self):
        with patch("apps.billing.usd_checkout_api.observed_rate") as fetch:
            result = self.client.post(
                self.base + "usd-quote/", {"plan_code": "flex"}, format="json",
            )
            self.assertEqual(result.status_code, 404)
            fetch.assert_not_called()
        self.assertFalse(UsdCheckoutQuote.objects.exists())
        self.assertFalse(BillingRecord.objects.exists())

    @override_settings(
        HOOKSTRIDE_CHECKOUT_MODE="usd",
        HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
        PAYSTACK_SECRET_KEY="sk_test_synthetic_only",
    )
    def test_matching_payment_lane_is_required(self):
        self.assertEqual(self.quote().status_code, 503)
        self.assertEqual(self.client.post(self.base + "checkout/").status_code, 503)
        self.assertFalse(BillingRecord.objects.exists())

    @override_settings(
        HOOKSTRIDE_CHECKOUT_MODE="usd",
        HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
        PAYSTACK_SECRET_KEY="sk_live_synthetic_only",
    )
    def test_live_unresolved_old_payment_blocks_without_changing_it(self):
        old = BillingRecord.objects.create(
            subscription=self.project.subscription,
            provider="direct", external_id="historic-test", plan_code="team", currency="GHS",
            amount_minor=9900, status="abandoned", occurred_at=timezone.now(),
        )
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            self.assertEqual(self.quote().status_code, 503)
        old.refresh_from_db()
        self.assertEqual(old.amount_minor, 9900)
        self.assertEqual(old.status, "abandoned")
        self.assertIsNone(old.purchase_terms)


@override_settings(
    HOOKSTRIDE_CHECKOUT_MODE="usd",
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.quarjoba.workers.dev",
    PAYSTACK_SECRET_KEY="sk_test_synthetic_only",
)
class UsdCheckoutSettlementTests(CheckoutFixture, TestCase):
    def test_owner_quote_and_exact_flex_settlement_once(self):
        offer = self.quote(bundles=2)
        self.assertEqual(offer.status_code, 201)
        self.assertEqual(offer.data["list_amount_minor"], 599)
        self.assertEqual(offer.data["amount_minor"], 7488)
        self.assertEqual(offer.data["currency"], "GHS")
        self.assertTrue(offer.data["test_mode"])
        self.assertFalse(BillingRecord.objects.exists())
        with patch("apps.billing.usd_checkout_api._paystack",
                   return_value={"authorization_url": "https://checkout.paystack.com/test"}) as p:
            first = self.confirm(offer)
            retry = self.confirm(offer)
            self.assertEqual(first.status_code, 201)
            self.assertEqual(retry.status_code, 200)
            self.assertEqual(first.data, retry.data)
            self.assertEqual(p.call_count, 1)
            self.assertEqual(p.call_args.kwargs["payload"]["amount"], "7488")
        record = BillingRecord.objects.get()
        payment = {
            "reference": record.external_id, "status": "success", "amount": 7488, "currency": "GHS",
        }
        with patch("apps.billing.views._paystack", return_value=payment):
            self.assertEqual(_reconcile_verified_payment(record.external_id), "succeeded")
            self.assertEqual(_reconcile_verified_payment(record.external_id), "already")
        self.project.subscription.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(self.project.subscription.metadata["flex_credits"], 20_000)
        self.assertEqual(record.credits_granted, 20_000)

    def test_team_settles_one_period_without_creating_renewal_consent(self):
        offer = self.quote(code="team")
        self.assertEqual(offer.status_code, 201)
        self.assertEqual(offer.data["amount_minor"], 21238)
        with patch("apps.billing.usd_checkout_api._paystack",
                   return_value={"authorization_url": "https://checkout.paystack.com/test"}):
            payment = self.confirm(offer)
        self.assertEqual(payment.status_code, 201)
        record = BillingRecord.objects.get()
        supplied = {
            "reference": record.external_id, "status": "success", "amount": 21238,
            "currency": "GHS",
        }
        with patch("apps.billing.views._paystack", return_value=supplied):
            self.assertEqual(_reconcile_verified_payment(record.external_id), "succeeded")
            self.assertEqual(_reconcile_verified_payment(record.external_id), "already")
        self.project.subscription.refresh_from_db()
        self.assertEqual(self.project.subscription.plan_code, "team")
        self.assertLess(
            abs(self.project.subscription.current_period_end - timezone.now() - timedelta(days=30)),
            timedelta(minutes=1),
        )
        self.assertEqual(self.project.subscription.metadata, {})

    def test_stale_fx_leaves_no_quote(self):
        self.observation = RateObservation(Decimal("12.5"), timezone.now() - timedelta(hours=40))
        self.assertEqual(self.quote().status_code, 503)
        self.assertFalse(UsdCheckoutQuote.objects.exists())

    def test_expired_and_foreign_quote_cannot_initialize(self):
        offer = self.quote(code="team")
        self.assertEqual(offer.data["list_amount_minor"], 1699)
        foreign = get_user_model().objects.create_user(username="foreign-quote@example.com")
        self.client.force_authenticate(user=foreign)
        self.assertEqual(self.confirm(offer).status_code, 404)
        self.client.force_authenticate(user=self.owner)
        UsdCheckoutQuote.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.confirm(offer).status_code, 409)
        self.assertFalse(BillingRecord.objects.exists())

    def test_uncertain_provider_response_never_reinitializes(self):
        offer = self.quote()
        with patch("apps.billing.usd_checkout_api._paystack", side_effect=ValueError) as p:
            self.assertEqual(self.confirm(offer).status_code, 503)
            self.assertEqual(self.confirm(offer).status_code, 503)
            self.assertEqual(p.call_count, 1)
        self.assertEqual(BillingRecord.objects.get().status, "pending")
