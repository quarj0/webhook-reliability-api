"""The staging preview is read-only, scoped, and not an activation check."""

import json
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from config.billing_catalog import catalog_defaults, staging_catalog_preview

COMMAND = "apps.controlplane.management.commands.preview_staging_billing"
TEST_KEY = "sk_test_fixture_never_print"


@override_settings(
    ALLOWED_HOSTS=["api-dev.hookstride.com", "hookstride-dev.quarjoba.workers.dev"],
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride-dev.quarjoba.workers.dev",
    CONTROL_DEFAULT_EVENT_QUOTA=1_000,
    HOOKSTRIDE_FREE_PLAN={"monthly_event_quota": 1_000},
    HOOKSTRIDE_DIRECT_PLANS=catalog_defaults()[1],
    HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=False,
    HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
    HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=True,
    PAYSTACK_SECRET_KEY=TEST_KEY,
)
class StagingBillingPreviewTests(SimpleTestCase):
    def preview(self, override="", legacy=0, legacy_refunds=0):
        with (
            patch.dict("os.environ", {"BILLING_PLANS_JSON": override}),
            patch(COMMAND + "._unsettled_legacy_count", return_value=legacy),
            patch(COMMAND + "._legacy_settled_refund_counts", return_value={
                "flex_with_recorded_grant": 1,
                "without_authoritative_refund_terms": legacy_refunds,
            }),
            patch("apps.billing.views._paystack") as provider,
        ):
            output = call_command("preview_staging_billing", stdout=StringIO())
        provider.assert_not_called()
        self.assertNotIn(TEST_KEY, output)
        return json.loads(output)

    def test_commercial_flag_and_checkout_catalog_are_independent(self):
        with override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=True):
            report = self.preview()
        self.assertTrue(report["commercial_entitlements_flag"])
        self.assertFalse(report["revised_sandbox_catalog_flag"])
        self.assertFalse(report["provider_mode_verified"])
        self.assertEqual(report["paystack_key_mode"], "test_prefix_only")
        self.assertEqual(report["active"]["offers"]["team"]["amount_minor"], 9_900)
        preview = report["proposed_preview_not_a_checkout_quote"]
        self.assertEqual(preview["default_event_quota"], 50_000)
        self.assertEqual(preview["offers"]["team"]["amount_minor"], 19_900)
        self.assertEqual(preview["offers"]["flex"]["credits_per_purchase"], 25_000)

    def test_known_legacy_default_pending_rows_keep_their_settlement_path(self):
        report = self.preview(legacy=1)
        self.assertEqual(report["unsnapshotted_unsettled_legacy_count"], 1)
        self.assertTrue(report["unsnapshotted_settlement_legacy_defaults_preserved"])
        self.assertEqual(report["local_blockers"], [])
        self.assertFalse(report["provider_mode_verified"])

    @override_settings(PAYSTACK_SECRET_KEY="sk_live_fixture_never_print")
    def test_existing_override_remains_active_and_live_key_blocks(self):
        report = self.preview(override=json.dumps({
            "team": {"amount_minor": 9901, "monthly_event_quota": 99000},
        }), legacy=2)
        self.assertEqual(report["catalog_source"], "operator_override")
        self.assertEqual(report["active"]["offers"]["team"]["amount_minor"], 9901)
        self.assertEqual(report["paystack_key_mode"], "live")
        self.assertNotIn("sk_live_fixture_never_print", json.dumps(report))
        self.assertEqual(len(report["local_blockers"]), 3)

    @override_settings(
        HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
        HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=False,
    )
    def test_preflight_blocks_unsafe_changes_without_showing_payment_references(self):
        report = self.preview(legacy_refunds=2)
        self.assertEqual(report["historical_unsnapshotted_settled"], {
            "flex_with_recorded_grant": 1,
            "without_authoritative_refund_terms": 2,
        })
        self.assertEqual(len(report["local_blockers"]), 3)
        self.assertFalse(report["provider_mode_verified"])

    def test_refuses_production_and_extra_hosts_before_reading_records(self):
        for hosts in (
            ["api.hookstride.com"],
            ["api-dev.hookstride.com", "*"],
            ["api-dev.hookstride.com", "api.hookstride.voteeasy.net"],
            ["api-dev.hookstride.com", "arbitrary.example.test"],
            ["api-dev.hookstride.com", "other.quarjoba.workers.dev"],
            ["hookstride-dev.quarjoba.workers.dev"],
        ):
            with (
                self.subTest(hosts=hosts),
                override_settings(ALLOWED_HOSTS=hosts),
                patch(COMMAND + "._unsettled_legacy_count") as records,
                self.assertRaisesMessage(CommandError, "only the canonical staging Worker"),
            ):
                call_command("preview_staging_billing")
            records.assert_not_called()

class StagingOfferPreviewTests(SimpleTestCase):
    def test_noncheckout_preview_requires_canonical_isolated_staging(self):
        configured = {
            "allowed_hosts": ["api-dev.hookstride.com"],
            "frontend_origin": "https://hookstride-dev.quarjoba.workers.dev",
            "paystack_key": "",
            "override": False,
            "revised": False,
        }
        for key in ("", TEST_KEY):
            preview = staging_catalog_preview(**{**configured, "paystack_key": key})
            self.assertEqual(preview["mode"], "preview_only")
            self.assertEqual(preview["offers"]["team"]["amount_minor"], 19_900)
            self.assertNotIn(TEST_KEY, json.dumps(preview))
        preview = staging_catalog_preview(**{
            **configured, "allowed_hosts": [
                "api-dev.hookstride.com", "hookstride-dev.quarjoba.workers.dev",
            ],
        })
        self.assertEqual(preview["mode"], "preview_only")
        for change in (
            {"allowed_hosts": ["api-dev.hookstride.com", "api.hookstride.com"]},
            {"allowed_hosts": ["api-dev.hookstride.com", ".hookstride.com"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "api.hookstride.voteeasy.net"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "arbitrary.example.test"]},
            {"allowed_hosts": ["api-dev.hookstride.com", "other.quarjoba.workers.dev"]},
            {"allowed_hosts": ["hookstride-dev.quarjoba.workers.dev"]},
            {"frontend_origin": "https://hookstride.com"},
            {"paystack_key": "sk_live_fixture"},
            {"paystack_key": "invalid_fixture"},
            {"override": True},
            {"revised": True},
        ):
            with self.subTest(change=change):
                self.assertIsNone(staging_catalog_preview(**{**configured, **change}))
