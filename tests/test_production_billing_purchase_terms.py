import json
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.billing.purchase_terms import snapshot_purchase_terms
from apps.billing.views import _plan_catalog, _reconcile_verified_payment
from apps.controlplane.models import BillingRecord
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project


class DirectPurchaseTermsTests(TestCase):
    def setUp(self):
        verified_user(email="purchase@example.com", workspace_name="Purchase terms")
        self.project = Project.objects.get()
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            self.legacy = _plan_catalog(legacy_defaults=True)
        self.revised = {
            **self.legacy,
            "flex": {**self.legacy["flex"], "credits_per_purchase": 25_000},
            "team": {
                **self.legacy["team"],
                "amount_minor": 19900,
                "monthly_event_quota": 250_000,
            },
        }

    def pending(self, code, plan=None, *, terms=True):
        plan = plan or self.legacy[code]
        return BillingRecord.objects.create(
            subscription=self.project.subscription,
            provider="direct",
            external_id=f"test-{code}",
            plan_code=code,
            currency=plan["currency"],
            amount_minor=plan["amount_minor"],
            status="pending",
            occurred_at=timezone.now(),
            purchase_terms=snapshot_purchase_terms(plan) if terms else None,
        )

    def verify(self, record, live_catalog):
        payment = {
            "reference": record.external_id,
            "status": "success",
            "amount": record.amount_minor,
            "currency": record.currency,
        }
        with (
            patch("apps.billing.views._paystack", return_value=payment),
            patch.dict("os.environ", {"BILLING_PLANS_JSON": json.dumps(live_catalog)}),
        ):
            return _reconcile_verified_payment(record.external_id)

    def test_equal_price_old_flex_grants_original_credits_only_once(self):
        record = self.pending("flex")
        self.assertEqual(self.verify(record, self.revised), "succeeded")
        self.assertEqual(self.verify(record, self.revised), "already")
        record.refresh_from_db()
        self.project.subscription.refresh_from_db()
        self.assertEqual(record.credits_granted, 10_000)
        self.assertEqual(self.project.subscription.metadata["flex_credits"], 10_000)

    def test_old_team_honors_original_price_and_quota(self):
        record = self.pending("team")
        self.assertEqual(self.verify(record, self.revised), "succeeded")
        self.project.refresh_from_db()
        self.assertEqual(self.project.monthly_event_quota, 100_000)

    def test_snapshot_aware_rollback_preserves_a_new_team_reservation(self):
        record = self.pending("team", self.revised["team"])
        self.assertEqual(self.verify(record, self.legacy), "succeeded")
        self.project.refresh_from_db()
        self.assertEqual(self.project.monthly_event_quota, 250_000)

    def test_corrupt_terms_never_use_current_catalog(self):
        record = self.pending("flex")
        record.purchase_terms["credits_per_purchase"] = True
        record.save(update_fields=["purchase_terms"])
        before = (record.subscription.plan_code, record.subscription.metadata)
        self.assertEqual(self.verify(record, self.legacy), "mismatch")
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.UNVERIFIED)
        self.assertIsNone(record.credits_granted)
        record.subscription.refresh_from_db()
        self.assertEqual((record.subscription.plan_code, record.subscription.metadata), before)

    def test_unsnapshotted_team_does_not_infer_terms_from_new_amount(self):
        record = self.pending("team", terms=False)
        before = (record.subscription.plan_code, record.subscription.metadata)
        self.assertEqual(self.verify(record, self.revised), "mismatch")
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.UNVERIFIED)
        self.assertIsNone(record.credits_granted)
        record.subscription.refresh_from_db()
        self.assertEqual((record.subscription.plan_code, record.subscription.metadata), before)
