import json
import os
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings


class PublicBillingCatalogTests(SimpleTestCase):
    url = "/api/v1/billing/catalog/"
    catalog = {
        "team": {
            "amount_minor": 19900,
            "monthly_event_quota": 250_000,
            "billing_kind": "period",
            "description": "internal notes must not be returned",
        },
        "flex": {
            "amount_minor": 3000,
            "billing_kind": "credits",
            "credits_per_purchase": 25_000,
        },
    }

    @override_settings(CONTROL_DEFAULT_EVENT_QUOTA=50_000)
    def test_both_urlconfs_expose_only_the_active_new_customer_offers(self):
        for urlconf in ("config.urls", "config.api_urls"):
            with (
                self.subTest(urlconf=urlconf),
                override_settings(ROOT_URLCONF=urlconf),
            ):
                with patch.dict(
                    os.environ, {"BILLING_PLANS_JSON": json.dumps(self.catalog)}
                ):
                    response = self.client.get(self.url, secure=True)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertEqual(
                    response.json(),
                    {
                        "schema_version": 1,
                        "currency": "GHS",
                        "free": {"monthly_event_quota": 50_000},
                        "team": {
                            "amount_minor": 19900,
                            "monthly_event_quota": 250_000,
                            "period_days": 30,
                        },
                        "flex": {"amount_minor": 3000, "credits_per_purchase": 25_000},
                    },
                )

    @override_settings(CONTROL_DEFAULT_EVENT_QUOTA=50_000)
    def test_canonical_v2_catalog_matches_existing_offer_without_checkout(self):
        for urlconf in ("config.urls", "config.api_urls"):
            with (
                self.subTest(urlconf=urlconf),
                override_settings(ROOT_URLCONF=urlconf),
                patch.dict(os.environ, {"BILLING_PLANS_JSON": json.dumps(self.catalog)}),
            ):
                old = self.client.get(self.url, secure=True)
                new = self.client.get("/control/v2/billing/catalog/", secure=True)
                self.assertEqual(new.status_code, 200)
                self.assertEqual(new.json(), old.json())
                self.assertIn("no-store", new.headers["Cache-Control"])
                self.assertEqual(
                    self.client.post("/control/v2/billing/catalog/", secure=True).status_code, 405,
                )

    def test_invalid_missing_or_unsupported_catalog_does_not_advertise_prices(self):
        disallowed = {
            **self.catalog,
            "flex": {**self.catalog["flex"], "currency": "USD"},
        }
        for override in ("{", "{}", json.dumps(disallowed)):
            with self.subTest(override=override):
                with patch.dict(os.environ, {"BILLING_PLANS_JSON": override}):
                    response = self.client.get(self.url, secure=True)
                self.assertEqual(response.status_code, 503)
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertEqual(
                    response.json(), {"detail": "Pricing is temporarily unavailable."}
                )

    def test_public_route_cannot_start_checkout(self):
        response = self.client.post(self.url, secure=True)
        self.assertEqual(response.status_code, 405)

    @patch.dict(os.environ, {"BILLING_PLANS_JSON": ""})
    def test_preview_cannot_supply_public_offer_when_legacy_settings_are_active(self):
        from config.billing_catalog import catalog_defaults

        quota, plans = catalog_defaults()
        with override_settings(CONTROL_DEFAULT_EVENT_QUOTA=quota, HOOKSTRIDE_DIRECT_PLANS=plans):
            response = self.client.get(self.url, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["free"]["monthly_event_quota"], 1000)
        self.assertEqual(response.json()["team"]["amount_minor"], 9900)
        self.assertEqual(response.json()["flex"]["credits_per_purchase"], 10_000)
