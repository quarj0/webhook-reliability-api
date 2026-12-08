"""Sandbox payment contracts; tests never contact the rate feed or Paystack."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import httpx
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
        self.assertEqual(totals[:4], [299, 599, 899, 1199])
        self.assertEqual(totals[-1], 1699)
        self.assertIs(response.data["test_mode"], True)
        self.rate.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @patch(f"{API}._paystack", return_value={
        "authorization_url": "https://checkout.paystack.com/test-session",
    })
    def test_checkout_consumes_quote_once_and_does_not_recalculate_it(self, provider):
        quoted = self.quote(plan_code="flex", flex_bundles=2)
        self.assertEqual(quoted.status_code, 201, quoted.data)
        data = quoted.json()
        self.assertEqual(data["list_amount_minor"], 599)
        self.assertEqual(data["amount_minor"], 7129)
        self.assertEqual(data["credits_per_purchase"], 50000)
        self.assertNotIn("fx_ghs_per_usd", data)
        self.rate.return_value = RateObservation(Decimal("23"), timezone.now())
        first = self.confirm(data["quote_id"])
        self.assertEqual(first.status_code, 201, first.data)
        second = self.confirm(data["quote_id"])
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.json(), second.json())
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["payload"]["currency"], "GHS")
        self.assertEqual(provider.call_args.kwargs["payload"]["amount"], "7129")
        record = BillingRecord.objects.get()
        self.assertEqual(record.reserved_plan["credits_per_purchase"], 50000)
        self.assertEqual(record.usdcheckoutquote.list_amount_minor, 599)
        self.assertNotIn("renewal_reference", self.project.subscription.metadata)
        payment = {
            "status": "success", "reference": record.external_id, "amount": 7129,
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
        self.assertEqual(record.credits_granted, 50000)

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

    def test_all_order_types_settle_through_paystack_adapter(self):
        for plan_code, bundles, usd_minor, ghs_minor, credits in (
            ("flex", 1, 299, 3558, 25000),
            ("flex", 2, 599, 7129, 50000),
            ("team", 1, 1699, 20220, 0),
        ):
            with self.subTest(plan_code=plan_code, bundles=bundles):
                owner = verified_user(
                    email=f"adapter-{plan_code}-{bundles}@example.com",
                    workspace_name=f"Adapter {plan_code} {bundles}",
                )
                project = create_test_project(owner)
                self.client.force_authenticate(owner)
                self.url = f"/control/v1/projects/{project.pk}/billing"
                response = self.quote(plan_code=plan_code, flex_bundles=bundles)
                self.assertEqual(response.status_code, 201, response.data)
                quote = response.json()
                self.assertIs(quote["test_mode"], True)
                self.assertEqual(quote["list_currency"], "USD")
                self.assertEqual(quote["list_amount_minor"], usd_minor)
                self.assertEqual(quote["currency"], "GHS")
                self.assertEqual(quote["amount_minor"], ghs_minor)
                self.assertEqual(quote["credits_per_purchase"], credits)
                init_url = "https://api.paystack.co/transaction/initialize"
                checkout_url = "https://checkout.paystack.com/transport-fixture"
                init_reply = httpx.Response(
                    200, request=httpx.Request("POST", init_url),
                    json={"status": True, "data": {"authorization_url": checkout_url}},
                )
                with patch("apps.billing.views.httpx.post", return_value=init_reply) as send:
                    confirmed = self.confirm(quote["quote_id"])
                    self.assertEqual(confirmed.status_code, 201, confirmed.data)
                    duplicate = self.confirm(quote["quote_id"])
                    self.assertEqual(duplicate.status_code, 200, duplicate.data)
                    self.assertEqual(duplicate.json(), confirmed.json())
                reference = confirmed.json()["reference"]
                self.assertEqual(confirmed.json()["authorization_url"], checkout_url)
                send.assert_called_once_with(
                    init_url, timeout=12, headers={
                        "Authorization": "Bearer sk_test_fixture_only",
                        "Content-Type": "application/json",
                    },
                    json={
                        "email": owner.email, "amount": str(ghs_minor), "currency": "GHS",
                        "reference": reference,
                        "callback_url": (
                            f"{STAGING_FRONTEND_ORIGIN}/dashboard/projects/{project.pk}/billing"
                        ),
                    },
                )
                verify_url = f"https://api.paystack.co/transaction/verify/{reference}"
                verify_reply = httpx.Response(
                    200, request=httpx.Request("GET", verify_url),
                    json={"status": True, "data": {
                        "status": "success", "reference": reference, "amount": ghs_minor,
                        "currency": "GHS",
                    }},
                )
                with patch("apps.billing.views.httpx.get", return_value=verify_reply) as fetch:
                    for _ in range(2):
                        settled = self.client.post(
                            f"{self.url}/verify/", {"reference": reference},
                            format="json", secure=True,
                        )
                        self.assertEqual(settled.status_code, 200, settled.data)
                fetch.assert_called_once()
                self.assertEqual(fetch.call_args.args, (verify_url,))
                record = BillingRecord.objects.get(external_id=reference)
                project.subscription.refresh_from_db()
                self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)
                self.assertEqual(project.subscription.plan_code, plan_code)
                self.assertNotIn("renewal_reference", project.subscription.metadata)
                if plan_code == "team":
                    # A prepaid Team period reserves an allowance, not Flex credits.
                    self.assertIsNone(record.credits_granted)
                    project.refresh_from_db()
                    self.assertEqual(project.monthly_event_quota, 250_000)
                    remaining = project.subscription.current_period_end - timezone.now()
                    self.assertGreater(remaining, timedelta(days=29, hours=23))
                    self.assertLessEqual(remaining, timedelta(days=30))
                else:
                    self.assertEqual(record.credits_granted, credits)
