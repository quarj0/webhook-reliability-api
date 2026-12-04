"""Verify legacy defaults remain unchanged until isolated activation."""

from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.billing.purchase_terms import record_plan
from config.billing_catalog import catalog_defaults, verify_dev_sandbox_key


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

    @override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True)
    def test_unsnapshotted_reference_never_inherits_revised_defaults(self):
        record = SimpleNamespace(plan_code="flex", reserved_plan=None)
        legacy = {"flex": {"credits_per_purchase": 10_000}}
        self.assertIsNone(record_plan(record, lambda: legacy))
        with override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=False):
            self.assertEqual(record_plan(record, lambda: legacy), legacy["flex"])
