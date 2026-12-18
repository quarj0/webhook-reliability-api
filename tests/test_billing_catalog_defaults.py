"""Verify legacy defaults remain unchanged until isolated activation."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.billing.purchase_terms import record_plan, snapshot_plan
from apps.billing.views import PaystackReferenceNotFound, _reconcile_verified_payment
from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from config.billing_catalog import (
    catalog_defaults,
    verify_dev_sandbox_key,
    verify_revised_staging_catalog,
)
from tests.project_fixtures import create_test_project


class BillingCatalogDefaultsTests(SimpleTestCase):
    def test_legacy_defaults_are_unchanged(self):
        free, plans = catalog_defaults()
        self.assertEqual(free, 1_000)
        self.assertEqual(plans["team"]["amount_minor"], 9_900)
        self.assertEqual(plans["team"]["monthly_event_quota"], 100_000)
        self.assertEqual(plans["flex"]["credits_per_purchase"], 10_000)

    def test_explicit_revised_defaults(self):
        free, plans = catalog_defaults(revised=True)
        self.assertEqual(free, 50_000)
        self.assertEqual(plans["team"]["amount_minor"], 19_900)
        self.assertEqual(plans["team"]["monthly_event_quota"], 250_000)
        self.assertEqual(plans["flex"]["credits_per_purchase"], 25_000)

    def test_sandbox_accepts_disabled_checkout_or_test_mode_key(self):
        for key in ("", "  ", "sk_test_fixture"):
            with self.subTest(key=key):
                verify_dev_sandbox_key(key)

    def test_sandbox_rejects_live_or_ambiguous_keys_without_exposing_them(self):
        for key in ("sk_live_fixture", "rk_fixture", "sk_test_"):
            with self.subTest(prefix=key.split("_")[0]):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    verify_dev_sandbox_key(key)
                self.assertNotIn(key, str(caught.exception))

    def test_startup_restricts_revised_catalog_to_unmodified_canonical_staging(self):
        staging = {
            "allowed_hosts": ["api-dev.hookstride.com"],
            "frontend_origin": "https://hookstride-dev.quarjoba.workers.dev",
            "paystack_key": "sk_test_fixture",
            "override": False,
        }
        verify_revised_staging_catalog(**staging)
        verify_revised_staging_catalog(**{**staging, "paystack_key": ""})
        verify_revised_staging_catalog(**{
            **staging, "allowed_hosts": [
                "api-dev.hookstride.com", "hookstride-dev.quarjoba.workers.dev",
            ],
        })
        for change in (
            {"allowed_hosts": ["api-dev.hookstride.com", "api.hookstride.com"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "*"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "api.hookstride.voteeasy.net"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "arbitrary.example.test"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "localhost"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "other.quarjoba.workers.dev"]},
            {"allowed_hosts": ["hookstride-dev.quarjoba.workers.dev"]},
            {"frontend_origin": "https://hookstride.com"},
            {"paystack_key": "sk_live_fixture"},
            {"override": True},
        ):
            with self.subTest(change=change), self.assertRaises(ImproperlyConfigured):
                verify_revised_staging_catalog(**{**staging, **change})

    @override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True)
    def test_unsnapshotted_reference_never_inherits_revised_defaults(self):
        record = SimpleNamespace(plan_code="flex", reserved_plan=None)
        legacy = {"flex": {"credits_per_purchase": 10_000}}
        self.assertIsNone(record_plan(record, lambda: legacy))
        with override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=False):
            self.assertEqual(record_plan(record, lambda: legacy), legacy["flex"])

@override_settings(
    ALLOWED_HOSTS=["api-dev.hookstride.com", "hookstride-dev.quarjoba.workers.dev"],
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.quarjoba.workers.dev",
    HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True,
    HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1],
    PAYSTACK_SECRET_KEY="sk_test_fixture",
)
class RevisedStagingLegacySettlementTests(TestCase):
    def setUp(self):
        owner = verified_user(email="staged-refund@example.com", workspace_name="Stages")
        self.subscription = create_test_project(owner).subscription
        self.record = BillingRecord.objects.create(
            subscription=self.subscription, provider="direct", external_id="whr_old_fixture",
            plan_code="flex", amount_minor=3_000, currency="GHS",
            status="unverified", occurred_at=timezone.now(),
        )

    def settle(self, *, amount=3_000, currency="GHS", overrides="", missing=False):
        result = {
            "reference": self.record.external_id, "amount": amount,
            "currency": currency, "status": "success",
        }
        with (
            patch.dict("os.environ", {"BILLING_PLANS_JSON": overrides}),
            patch("apps.billing.views._paystack", return_value=result) as provider,
        ):
            if missing:
                provider.side_effect = PaystackReferenceNotFound("Payment reference absent.")
            return _reconcile_verified_payment(self.record.external_id)

    def test_known_provider_success_uses_exact_pre_switch_legacy_defaults(self):
        self.assertEqual(self.settle(), "succeeded")
        self.assertEqual(self.settle(), "already")
        self.record.refresh_from_db()
        self.assertIsNone(self.record.reserved_plan)
        self.assertEqual(self.record.credits_granted, 10_000)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10_000)

    def test_unknown_reference_remains_untouched_without_original_integration_identity(self):
        BillingRecord.objects.filter(pk=self.record.pk).update(
            created_at=timezone.now() - timedelta(hours=2),
        )
        self.assertEqual(self.settle(missing=True), "unverified")
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, "unverified")
        self.assertEqual(self.record.provider_status, "")
        self.assertIsNone(self.record.checkout_absent_at)
        self.assertIsNone(self.record.credits_granted)

    def test_no_fallback_for_wrong_environment_amount_currency_or_override(self):
        self.assertEqual(self.settle(amount=3_001), "mismatch")
        self.assertEqual(self.settle(currency="USD"), "mismatch")
        for override in (
            {"PAYSTACK_SECRET_KEY": "sk_live_fixture"},
            {"PAYSTACK_SECRET_KEY": ""},
            {"PAYSTACK_SECRET_KEY": "not-a-paystack-mode"},
            {"ALLOWED_HOSTS": ["api.hookstride.com", "api-dev.hookstride.com"]},
            {"ALLOWED_HOSTS": ["api-dev.hookstride.com", "api.hookstride.voteeasy.net"]},
            {"ALLOWED_HOSTS": ["api-dev.hookstride.com", "arbitrary.example.test"]},
            {"ALLOWED_HOSTS": ["api-dev.hookstride.com", "other.quarjoba.workers.dev"]},
            {"ALLOWED_HOSTS": ["hookstride-dev.quarjoba.workers.dev"]},
            {"HOOKSTRIDE_FRONTEND_ORIGIN": "https://hookstride.com"},
        ):
            with self.subTest(override=override), override_settings(**override):
                self.assertEqual(self.settle(), "mismatch")
        self.assertEqual(self.settle(overrides="{}"), "mismatch")
        self.record.amount_minor = 3_001
        self.record.save(update_fields=["amount_minor"])
        self.assertEqual(self.settle(amount=3_001), "mismatch")
        self.record.refresh_from_db()
        self.assertIsNone(self.record.credits_granted)

    def test_persisted_new_checkout_terms_take_precedence(self):
        plan = catalog_defaults(revised=True)[1]["flex"]
        self.record.reserved_plan = snapshot_plan(plan)
        self.record.save(update_fields=["reserved_plan"])
        self.assertEqual(self.settle(), "succeeded")
        self.record.refresh_from_db()
        self.assertEqual(self.record.credits_granted, 25_000)
