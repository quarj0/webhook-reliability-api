from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from apps.billing.purchase_terms import record_plan, snapshot_plan, snapshot_purchase_terms


class BillingHistoryBridgeTests(SimpleTestCase):
    def setUp(self):
        self.plan = {
            "amount_minor": 3000, "currency": "GHS", "billing_kind": "credits",
            "monthly_event_quota": None, "credits_per_purchase": 10000,
        }
        self.record = SimpleNamespace(
            plan_code="flex", amount_minor=3000, currency="GHS",
            purchase_terms=snapshot_purchase_terms(self.plan), reserved_plan=None,
        )

    def catalog(self):
        self.fail("Snapshotted charges must never consult the current catalog")

    @override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True)
    def test_legacy_snapshot_survives_catalog_cutover(self):
        self.assertEqual(record_plan(self.record, self.catalog), self.plan)

    def test_explicit_invalid_snapshot_never_falls_back(self):
        self.record.purchase_terms["credits_per_purchase"] = True
        self.assertIsNone(record_plan(self.record, self.catalog))

    def test_two_snapshots_must_agree(self):
        self.record.reserved_plan = snapshot_plan(self.plan)
        self.assertEqual(record_plan(self.record, self.catalog), self.plan)
        self.record.reserved_plan["credits_per_purchase"] = 25000
        self.assertIsNone(record_plan(self.record, self.catalog))

    def test_development_snapshot_remains_supported(self):
        self.record.purchase_terms = None
        self.record.reserved_plan = snapshot_plan(self.plan)
        self.assertEqual(record_plan(self.record, self.catalog), self.plan)
