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

    def test_legacy_checkout_cannot_bypass_usd_quote(self):
        result = self.client.post(
            f"{self.url}/checkout/", {"plan_code": "team"}, format="json", secure=True,
        )
        self.assertEqual(result.status_code, 409)
        self.assertFalse(BillingRecord.objects.exists())

    def test_reject_retired_pack_and_stale_price(self):
        self.assertEqual(self.quote(plan_code="flex", flex_bundles=2).status_code, 400)
        quote = self.quote(plan_code="flex", flex_bundles=1).json()
        UsdCheckoutQuote.objects.filter(pk=quote["quote_id"]).update(list_amount_minor=299)
        self.assertEqual(self.confirm(quote["quote_id"]).status_code, 409)
        self.assertFalse(BillingRecord.objects.exists())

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

    def activate_recurring_team(self):
        from cryptography.fernet import Fernet

        keys = override_settings(PAYSTACK_RENEWAL_ENCRYPTION_KEY=Fernet.generate_key().decode())
        keys.enable()
        self.addCleanup(keys.disable)
        quote = self.quote(plan_code="team").json()
        self.assertTrue(quote["team_renewal_available"])
        with patch(f"{API}._paystack", return_value={
            "authorization_url": "https://checkout.paystack.com/test-session",
        }) as provider:
            response = self.client.post(
                f"{self.url}/usd-checkout/", {"quote_id": quote["quote_id"], "renew_team": True},
                format="json", secure=True,
            )
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(provider.call_args.kwargs["payload"]["channels"], ["card"])
            self.assertEqual(self.confirm(quote["quote_id"]).status_code, 409)
        record = BillingRecord.objects.get()
        payment = {
            "status": "success", "reference": record.external_id, "amount": record.amount_minor,
            "currency": "GHS", "customer": {"email": self.owner.email},
            "authorization": {
                "channel": "card", "reusable": True, "authorization_code": "AUTH_fixture",
            },
        }
        with patch("apps.billing.views._paystack", return_value=payment):
            result = self.client.post(
                f"{self.url}/verify/", {"reference": record.external_id},
                format="json", secure=True,
            )
        self.assertEqual(result.status_code, 200, result.data)
        sub = record.subscription
        sub.refresh_from_db()
        self.assertIn("renewal_token", sub.metadata)
        sub.current_period_end = timezone.now() - timedelta(seconds=1)
        sub.save(update_fields=["current_period_end"])
        return sub, record.amount_minor

    def test_usd_changed_rate_needs_new_checkout(self):
        from apps.billing.renewal import reserve_renewal

        sub, _ = self.activate_recurring_team()
        self.rate.return_value = RateObservation(Decimal("12.3"), timezone.now())
        self.assertIsNone(reserve_renewal(sub.pk))
        sub.refresh_from_db()
        self.assertTrue(sub.metadata["usd_requote"])
        self.assertNotIn("renewal_token", sub.metadata)
        self.assertEqual(BillingRecord.objects.count(), 1)

    def test_changed_price_follows_workspace_until_new_team_purchase(self):
        from apps.billing.renewal import reserve_renewal, workspace_team_change
        from apps.controlplane.models import ProjectSubscription
        from apps.webhooks.models import Project

        sub, _ = self.activate_recurring_team()
        self.rate.return_value = RateObservation(Decimal("12.3"), timezone.now())
        self.assertIsNone(reserve_renewal(sub.pk))
        account = self.project.account
        sibling = Project.objects.create(account=account, name="Sibling", slug="sibling")
        other, _ = ProjectSubscription.objects.get_or_create(project=sibling)
        response = self.client.get(f"/control/v1/projects/{sibling.pk}/billing/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["workspace_team_change"]["renewal_price_changed"])
        foreign = verified_user(email="other@example.com", workspace_name="Other")
        foreign_account = create_test_project(foreign).account_id
        self.assertNotIn("renewal_price_changed", workspace_team_change(foreign_account))
        later = BillingRecord.objects.create(
            subscription=other, provider="direct", external_id="later-team",
            plan_code="team", amount_minor=42000, currency="GHS", status="pending",
            occurred_at=timezone.now() + timedelta(days=1),
        )
        self.assertNotIn("renewal_price_changed", workspace_team_change(account.pk))
        later.status = BillingRecord.Status.ABANDONED
        later.save(update_fields=["status"])
        self.assertTrue(workspace_team_change(account.pk)["renewal_price_changed"])
        BillingRecord.objects.create(
            subscription=other, provider="direct", external_id="new-team",
            plan_code="team", amount_minor=42000, currency="GHS", status="succeeded",
            occurred_at=timezone.now() + timedelta(days=2),
        )
        self.assertNotIn("renewal_price_changed", workspace_team_change(account.pk))

    def test_usd_rate_outage_then_same_amount_reserved_once(self):
        from apps.billing.renewal import reserve_renewal

        sub, amount = self.activate_recurring_team()
        self.rate.side_effect = ValueError("no FX")
        self.assertIsNone(reserve_renewal(sub.pk))
        self.rate.side_effect = None
        self.assertEqual(reserve_renewal(sub.pk)["amount"], str(amount))
        self.assertIsNone(reserve_renewal(sub.pk))

    def test_usd_lower_amount_also_requires_confirmation(self):
        from apps.billing.renewal import reserve_renewal

        sub, _ = self.activate_recurring_team()
        self.rate.return_value = RateObservation(Decimal("10.9"), timezone.now())
        self.assertIsNone(reserve_renewal(sub.pk))
        self.rate.return_value = self.observation
        self.assertIsNone(reserve_renewal(sub.pk))
        self.assertEqual(BillingRecord.objects.count(), 1)

    def test_usd_cancellation_during_fx_prevents_reservation(self):
        from apps.billing.renewal import cancel_workspace_team_renewal, reserve_renewal

        sub, _ = self.activate_recurring_team()

        def cancel_and_return_rate():
            cancel_workspace_team_renewal(self.project.account_id)
            return self.observation

        self.rate.side_effect = cancel_and_return_rate
        self.assertIsNone(reserve_renewal(sub.pk))
        self.assertEqual(BillingRecord.objects.count(), 1)

    def test_unissued_consent_blocks_only_until_confirmed_absent(self):
        from cryptography.fernet import Fernet

        from apps.billing.renewal import checkout_integration_identity, note_absent_checkout

        with override_settings(PAYSTACK_RENEWAL_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            def start():
                quote = self.quote(plan_code="team").json()
                return self.client.post(
                    f"{self.url}/usd-checkout/",
                    {"quote_id": quote["quote_id"], "renew_team": True},
                    format="json", secure=True,
                )
            with patch(f"{API}._paystack", side_effect=ValueError):
                start()
            old = BillingRecord.objects.get()
            identity = checkout_integration_identity()
            note_absent_checkout(old.external_id, identity)
            self.assertEqual(start().status_code, 409)
            BillingRecord.objects.filter(pk=old.pk).update(
                created_at=timezone.now() - timedelta(hours=2),
            )
            note_absent_checkout(old.external_id, identity)
            with patch(f"{API}._paystack", return_value={
                "authorization_url": "https://checkout.paystack.com/test-session",
            }):
                self.assertEqual(start().status_code, 201)
            new = BillingRecord.objects.exclude(pk=old.pk).get()
            note_absent_checkout(old.external_id, identity)
            self.assertEqual(new.subscription.metadata["renewal_reference"], new.external_id)
