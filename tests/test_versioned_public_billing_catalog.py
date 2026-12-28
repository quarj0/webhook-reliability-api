from django.test import SimpleTestCase
from django.urls import reverse

from apps.billing.continuity_pricing import candidate_catalog, planning_quote
from apps.billing.pricing_preview_api import pricing_catalog_revision


class VersionedPublicBillingCatalogTests(SimpleTestCase):
    def test_exact_current_prices_and_no_checkout_authority(self):
        result = self.client.get(reverse("control-public-versioned-billing-catalog"))
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(data["catalog_revision"], pricing_catalog_revision())
        self.assertEqual(data["catalog"], candidate_catalog())
        self.assertFalse(data["payment_available"])
        self.assertEqual((data["display_currency"], data["settlement_currency"]), ("USD", "GHS"))
        plans = data["catalog"]["plans"]
        self.assertEqual(
            [(plans[p]["base_cents"], plans[p]["included_units"])
             for p in ("free", "flex", "team", "custom")],
            [(0, 50_000), (500, 25_000), (3500, 250_000), (10000, 1_000_000)],
        )
        self.assertEqual(
            [(pack["event_units"], pack["amount_cents"])
             for pack in data["catalog"]["flex_packages"]],
            [(25_000, 500), (100_000, 1250), (250_000, 2450), (1_000_000, 6200)],
        )
        self.assertEqual(
            planning_quote(
                "custom", 3_000_000, workspace_projects=15, retention_days=120,
                delivery_capacity_per_second=100,
            )["amount_cents"],
            21250,
        )
        self.assertEqual(data["credit_accounting"]["hold_hours"], 24)
        self.assertEqual(data["credit_rollover"]["team"], "included_expires_at_period_end")
        self.assertEqual(data["credit_rollover"]["flex"], "eligible_active_prepaid_packs_only")
        self.assertIn("no-store", result.headers["Cache-Control"])
        self.assertEqual(self.client.post(
            reverse("control-public-versioned-billing-catalog"),
        ).status_code, 405)
