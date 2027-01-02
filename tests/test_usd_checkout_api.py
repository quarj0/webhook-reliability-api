"""Sandbox payment contracts; tests never contact the rate feed or Paystack."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import UsdCheckoutQuote
from apps.billing.usd_fx import _parse
from apps.billing.usd_pricing import RateObservation
from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from config.billing_catalog import STAGING_API_HOST, STAGING_FRONTEND_ORIGIN, catalog_defaults
from tests.project_fixtures import create_test_project

API = "apps.billing.usd_checkout_api"


class FxParserTests(SimpleTestCase):
    def test_validates_pair_and_preserves_decimal(self):
        payload = (
            b'{"result":"success","base_code":"USD","time_last_update_unix":1700000000,'
            b'"rates":{"GHS":11.901}}'
        )
        self.assertEqual(_parse(payload).ghs_per_usd, Decimal("11.901"))
        for invalid in (
            payload.replace(b"USD", b"EUR"),
            payload.replace(b"11.901", b"true"),
            payload.replace(b"11.901", b"0"),
            payload.replace(b"1700000000", b"true"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _parse(invalid)


@override_settings(
    ALLOWED_HOSTS=[STAGING_API_HOST],
    HOOKSTRIDE_FRONTEND_ORIGIN=STAGING_FRONTEND_ORIGIN,
    HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1],
    HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=False,
    PAYSTACK_SECRET_KEY="sk_test_fixture_only",
)
class UsdCheckoutTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = verified_user(email="usd-owner@example.com", workspace_name="USD quotes")
        self.project = create_test_project(self.owner)
        self.client = APIClient(HTTP_HOST=STAGING_API_HOST)
        self.client.force_authenticate(self.owner)
        self.url = f"/control/v1/projects/{self.project.pk}/billing"
        self.observation = RateObservation(Decimal("11.901"), timezone.now())
        patcher = patch(f"{API}.observed_rate", return_value=self.observation)
        self.rate = patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict("os.environ", {"BILLING_PLANS_JSON": ""})
        env.start()
        self.addCleanup(env.stop)

    def quote(self, **data):
        return self.client.post(f"{self.url}/usd-quote/", data, format="json", secure=True)

    def confirm(self, quote_id):
        return self.client.post(
            f"{self.url}/usd-checkout/", {"quote_id": quote_id}, format="json", secure=True,
        )

    def test_sandbox_offers_do_not_fetch_fx_or_sell(self):
        response = self.client.get(f"{self.url}/usd-quote/", secure=True)
        self.assertEqual(response.status_code, 200, response.data)
        totals = [offer["list_amount_minor"] for offer in response.data["offers"]]
        self.assertEqual(totals[:4], [500, 1250, 2450, 6200])
        self.assertEqual(totals[-1], 3500)
        self.rate.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @patch(f"{API}._paystack", return_value={
        "authorization_url": "https://checkout.paystack.com/test-session",
    })
    def test_checkout_consumes_quote_once_and_does_not_recalculate_it(self, provider):
        quoted = self.quote(plan_code="flex", flex_bundles=4)
        self.assertEqual(quoted.status_code, 201, quoted.data)
        data = quoted.json()
        self.assertEqual(data["list_amount_minor"], 1250)
        self.assertEqual(data["amount_minor"], 14876)
        self.assertEqual(data["credits_per_purchase"], 100000)
        self.assertNotIn("fx_ghs_per_usd", data)
        self.rate.return_value = RateObservation(Decimal("23"), timezone.now())
        first = self.confirm(data["quote_id"])
        self.assertEqual(first.status_code, 201, first.data)
        second = self.confirm(data["quote_id"])
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.json(), second.json())
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["payload"]["currency"], "GHS")
        self.assertEqual(provider.call_args.kwargs["payload"]["amount"], "14876")
        record = BillingRecord.objects.get()
        self.assertEqual(record.reserved_plan["credits_per_purchase"], 100000)
        self.assertEqual(record.usdcheckoutquote.list_amount_minor, 1250)
        self.assertNotIn("renewal_reference", self.project.subscription.metadata)
        payment = {
            "status": "success", "reference": record.external_id, "amount": 14876,
            "currency": "GHS",
        }
        with patch("apps.billing.views._paystack", return_value=payment):
            result = self.client.post(
                f"{self.url}/verify/", {"reference": record.external_id},
                format="json", secure=True,
            )
        self.assertEqual(result.status_code, 200, result.data)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)
        self.assertEqual(record.credits_granted, 100000)

    @patch(f"{API}._paystack", side_effect=ValueError)
    def test_uncertain_provider_response_is_not_initialized_again(self, provider):
        quote = self.quote(plan_code="team").json()
        self.assertEqual(self.confirm(quote["quote_id"]).status_code, 503)
        self.assertEqual(self.confirm(quote["quote_id"]).status_code, 503)
        provider.assert_called_once()
        self.assertEqual(BillingRecord.objects.count(), 1)

    @patch(f"{API}._paystack")
    def test_stale_observation_or_expired_quote_cannot_reserve(self, provider):
        quote = self.quote(plan_code="team").json()
        UsdCheckoutQuote.objects.filter(pk=quote["quote_id"]).update(
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(self.confirm(quote["quote_id"]).status_code, 409)
        self.rate.return_value = RateObservation(
            Decimal("11.901"), timezone.now() - timedelta(hours=37),
        )
        self.assertEqual(self.quote(plan_code="team").status_code, 503)
        self.assertFalse(BillingRecord.objects.exists())
        provider.assert_not_called()

    @patch(f"{API}._paystack")
    def test_quote_cannot_be_used_by_a_different_project(self, provider):
        quote = self.quote(plan_code="team").json()
        other_owner = verified_user(email="other-usd@example.com", workspace_name="Other")
        other_project = create_test_project(other_owner)
        self.client.force_authenticate(other_owner)
        response = self.client.post(
            f"/control/v1/projects/{other_project.pk}/billing/usd-checkout/",
            {"quote_id": quote["quote_id"]}, format="json", secure=True,
        )
        self.assertEqual(response.status_code, 404)
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @override_settings(PAYSTACK_SECRET_KEY="sk_live_fixture_never_used")
    def test_live_key_cannot_issue_a_quote(self):
        self.assertEqual(self.quote(plan_code="team").status_code, 404)
        self.rate.assert_not_called()


    def test_only_current_pack_sizes_can_be_quoted(self):
        self.assertEqual(self.quote(plan_code="flex", flex_bundles=2).status_code, 400)
        large = self.quote(plan_code="flex", flex_bundles=40)
        self.assertEqual(large.status_code, 201)
        self.assertEqual(large.data["credits_per_purchase"], 1_000_000)
        self.assertEqual(large.data["list_amount_minor"], 6200)
        team = self.quote(plan_code="team")
        self.assertEqual(team.status_code, 201)
        self.assertEqual(team.data["monthly_event_quota"], 250_000)
        self.assertEqual(team.data["list_amount_minor"], 3500)
        self.assertFalse(BillingRecord.objects.exists())

    @override_settings(
        ALLOWED_HOSTS=["api.hookstride.com"],
        HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
        HOOKSTRIDE_DIRECT_PLANS=catalog_defaults()[1],
        PAYSTACK_SECRET_KEY="sk_live_fixture_never_sent",
    )
    @patch(f"{API}._paystack", return_value={
        "authorization_url": "https://checkout.paystack.com/mock",
    })
    def test_production_requires_explicit_mode_and_pins_quote(self, provider):
        self.client = APIClient(HTTP_HOST="api.hookstride.com")
        self.client.force_authenticate(self.owner)
        self.url = self.url.replace("/v1/", "/v2/")
        response = self.quote(plan_code="team")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["payment_mode"], "live")
        self.assertEqual(response.data["monthly_event_quota"], 250_000)
        quote_id = response.json()["quote_id"]
        self.assertEqual(self.confirm(quote_id).status_code, 409)
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())
        data = {"quote_id": quote_id, "payment_mode": "live"}
        url = f"{self.url}/usd-checkout/"
        with override_settings(PAYSTACK_SECRET_KEY="sk_live_rotated_fixture"):
            rotated = self.client.post(url, data, format="json", secure=True)
            self.assertEqual(rotated.status_code, 409)
        provider.assert_not_called()
        self.assertEqual(self.client.post(url, data, format="json", secure=True).status_code, 201)
        self.assertEqual(self.client.post(url, data, format="json", secure=True).status_code, 200)
        provider.assert_called_once()
        record = BillingRecord.objects.get()
        self.assertEqual(record.reserved_plan["monthly_event_quota"], 250_000)
        self.assertEqual(record.amount_minor, 41654)

    @override_settings(
        DEBUG=False, ALLOWED_HOSTS=["api.hookstride.com", "127.0.0.1"],
        HOOKSTRIDE_FRONTEND_ORIGIN="", HOOKSTRIDE_DIRECT_PLANS=catalog_defaults()[1],
        PAYSTACK_SECRET_KEY="sk_live_fixture_never_sent",
    )
    @patch(f"{API}._paystack", return_value={
        "authorization_url": "https://checkout.paystack.com/mock",
    })
    def test_canonical_production_without_origin_pins_catalog_and_callback(self, provider):
        self.client = APIClient(HTTP_HOST="api.hookstride.com")
        self.client.force_authenticate(self.owner)
        self.url = self.url.replace("/v1/", "/v2/")
        catalog = self.client.get("/control/v2/billing/catalog/", secure=True).json()
        billing = self.client.get(f"{self.url}/", secure=True).json()
        self.assertEqual(billing["usd_list_catalog"], catalog)
        features = billing["plan_feature_catalog"]
        self.assertTrue(features["free"]["polling_streams"])
        self.assertTrue(features["flex"]["bulk_replay"])
        self.assertFalse(features["flex"]["scheduled_replay"])
        self.assertTrue(features["team"]["scheduled_replay"])
        packs = [(25_000, 500), (100_000, 1250), (250_000, 2450), (1_000_000, 6200)]
        self.assertEqual(catalog["flex_packs"], [
            {"credits_per_purchase": units, "amount_minor": cents} for units, cents in packs
        ])
        self.assertEqual(catalog["team"]["amount_minor"], 3500)
        for units, cents in packs:
            quote = self.quote(plan_code="flex", flex_bundles=units // 25_000)
            self.assertEqual(quote.status_code, 201, quote.data)
            self.assertEqual(quote.data["list_amount_minor"], cents)
            self.assertEqual(quote.data["credits_per_purchase"], units)
            if units == 25_000:
                first = quote.json()["quote_id"]
        provider.assert_not_called()
        result = self.client.post(
            f"{self.url}/usd-checkout/", {"quote_id": first, "payment_mode": "live"},
            format="json", secure=True,
        )
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(provider.call_args.kwargs["payload"]["callback_url"],
                         f"https://hookstride.com/dashboard/projects/{self.project.pk}/billing")
        self.assertEqual(BillingRecord.objects.get().reserved_plan["credits_per_purchase"], 25_000)

    @override_settings(
        DEBUG=False, ALLOWED_HOSTS=["api.hookstride.com"],
        HOOKSTRIDE_FRONTEND_ORIGIN="", PAYSTACK_SECRET_KEY="sk_live_fixture_never_sent",
    )
    def test_origin_default_is_restricted_to_isolated_live_billing(self):
        from apps.billing.views import production_quote_scope

        for value in ("", "1", "STANDARD-V2"):
            with patch.dict("os.environ", {"HOOKSTRIDE_BILLING_USD_CUTOVER": value}):
                self.assertTrue(production_quote_scope())
        for key in ("sk_test_fixture", ""):
            with override_settings(PAYSTACK_SECRET_KEY=key):
                self.assertTrue(production_quote_scope())
                client = APIClient(HTTP_HOST="api.hookstride.com")
                client.force_authenticate(self.owner)
                path = self.url.replace("/v1/", "/v2/")
                self.assertEqual(client.get(f"{path}/usd-quote/", secure=True).status_code, 403)
        for change in (
            {"DEBUG": True}, {"HOOKSTRIDE_FRONTEND_ORIGIN": "https://other.example"},
            {"ALLOWED_HOSTS": ["api.hookstride.com", "other.example"]},
        ):
            with self.subTest(change=change), override_settings(**change):
                self.assertFalse(production_quote_scope())
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": "{}"}):
            self.assertFalse(production_quote_scope())

    @override_settings(HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com")
    def test_production_scope_rejects_ambiguous_hosts(self):
        from apps.billing.views import production_quote_scope

        for hosts in (
            "api.hookstride.com", ["api.hookstride.com.example.org"],
            ["api.hookstride.com", "*"], ["api.hookstride.com", "api-dev.hookstride.com"],
        ):
            with self.subTest(hosts=hosts), override_settings(ALLOWED_HOSTS=hosts):
                self.assertFalse(production_quote_scope())
