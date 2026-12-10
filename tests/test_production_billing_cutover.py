import json
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project


class ProductionBillingCutoverTests(TestCase):
    def setUp(self):
        verified_user(email="cutover@example.com", workspace_name="Cutover")
        self.subscription = Project.objects.get().subscription

    def record(self, status, *, terms=None, provider="direct", plan="flex", grant=None):
        return BillingRecord.objects.create(
            subscription=self.subscription,
            provider=provider,
            external_id=f"reference-{provider}-{plan}-{status}",
            plan_code=plan,
            amount_minor=3000,
            currency="GHS",
            status=status,
            occurred_at=timezone.now(),
            purchase_terms=terms,
            credits_granted=grant,
        )

    def run_preflight(self, *, blocked):
        out = StringIO()
        if blocked:
            with self.assertRaises(CommandError):
                call_command("check_production_billing_cutover", stdout=out)
        else:
            call_command("check_production_billing_cutover", stdout=out)
        self.assertNotIn("reference-", out.getvalue())
        return json.loads(out.getvalue())

    @patch.dict("os.environ", {"BILLING_PLANS_JSON": ""})
    def test_missing_or_corrupt_terms_block_even_after_local_abandonment(self):
        for state in ("pending", "failed", "abandoned"):
            self.record(state)
        damaged = self.record("succeeded", terms={"version": True})
        result = self.run_preflight(blocked=True)
        self.assertEqual(
            result["unsnapshotted_unsettled_by_status"],
            {"pending": 1, "failed": 1, "abandoned": 1},
        )
        self.assertEqual(result["invalid_snapshots_by_status"], {"succeeded": 1})
        damaged.refresh_from_db()
        self.assertEqual(damaged.purchase_terms, {"version": True})

    @patch.dict("os.environ", {"BILLING_PLANS_JSON": ""})
    def test_marketplaces_excluded_historical_manual_cases_reported(self):
        self.record("pending", provider="rapidapi")
        self.record("succeeded", plan="team")
        self.record("refunded")
        self.record("succeeded", grant=10_000)
        result = self.run_preflight(blocked=False)
        self.assertEqual(result["historical_team_without_snapshot"], 1)
        self.assertEqual(result["historical_flex_without_grant"], 1)
        self.assertEqual(result["writer_drain"], "requires_independent_evidence")
        self.assertFalse(result["production_activation_performed"])

    @patch.dict("os.environ", {"BILLING_PLANS_JSON": "{}"})
    def test_custom_catalog_requires_review_for_provenance(self):
        self.assertTrue(self.run_preflight(blocked=True)["custom_catalog_requires_review"])
