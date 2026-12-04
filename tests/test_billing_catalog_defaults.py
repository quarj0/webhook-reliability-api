"""Verify legacy defaults remain unchanged until isolated activation."""

from django.test import SimpleTestCase

from config.billing_catalog import catalog_defaults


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
