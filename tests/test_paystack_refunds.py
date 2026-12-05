"""Signed Paystack refund handling and project-isolated entitlement reconciliation."""

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict, _settle, reserve
from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.signatures import verify_paystack_signature
from apps.controlplane.models import BillingRecord, BillingRefund
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project, UsageMonthly
from tests.project_fixtures import create_test_project


def signed_header(raw, secret, timestamp):
    sig = hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha512
    ).hexdigest()
    return f"t={timestamp},v1=whk_test:{sig}"


class PaystackSignatureTests(TestCase):
    def test_modern_timestamped_signature_and_multiple_versions(self):
        raw = b'{"event":"charge.success"}'
        now = int(time.time())
        good = signed_header(raw, "whsec_example", now)
        self.assertTrue(verify_paystack_signature(
            raw, {"paystack-signature": "v1=whk_old:" + "0" * 128 + "," + good},
            webhook_secret="whsec_example", legacy_secret="sk_test_key",
        ))
        self.assertFalse(verify_paystack_signature(
            raw + b" ", {"paystack-signature": good}, webhook_secret="whsec_example",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"paystack-signature": signed_header(raw, "whsec_example", now - 301)},
            webhook_secret="whsec_example",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"paystack-signature": signed_header(raw, "whsec_example", now + 301)},
            webhook_secret="whsec_example",
        ))

    def test_legacy_fallback_and_invalid_new_header_cannot_downgrade(self):
        raw = b'{"event":"ping"}'
        legacy = hmac.new(b"sk_test_key", raw, hashlib.sha512).hexdigest()
        self.assertTrue(verify_paystack_signature(
            raw, {"x-paystack-signature": legacy},
            webhook_secret="whsec_example", legacy_secret="sk_test_key",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"x-paystack-signature": legacy, "paystack-signature": "invalid"},
            webhook_secret="whsec_example", legacy_secret="sk_test_key",
        ))
        self.assertFalse(verify_paystack_signature(
            raw, {"x-paystack-signature": legacy}, webhook_secret="whsec_example",
        ))


@override_settings(PAYSTACK_SECRET_KEY="sk_test_fake", PAYSTACK_WEBHOOK_SECRET="whsec_example")
class RefundWebhookTests(TestCase):
    @patch("apps.billing.tasks.process_paystack_refund.delay")
    def test_signed_refund_webhook_is_queued_and_ping_acknowledged(self, task):
        raw = json.dumps({"event": "refund.processed", "data": {
            "transaction_reference": "whr_test_charge", "refund_reference": None,
            "amount": "3000", "currency": "GHS",
        }}).encode()
        response = self.client.post(
            "/billing/webhooks/paystack/", raw, content_type="application/json",
            HTTP_PAYSTACK_SIGNATURE=signed_header(raw, "whsec_example", int(time.time())),
        )
        self.assertEqual(response.status_code, 200)
        task.assert_called_once_with("whr_test_charge", "", "3000", "GHS")

        raw_ping = b'{"event":"ping","data":{}}'
        response = self.client.post(
            "/billing/webhooks/paystack/", raw_ping, content_type="application/json",
            HTTP_PAYSTACK_SIGNATURE=signed_header(raw_ping, "whsec_example", int(time.time())),
        )
        self.assertEqual(response.status_code, 200)

    @patch("apps.billing.tasks.process_paystack_refund.delay")
    def test_bad_signature_never_queues_refund(self, task):
        raw = b'{"event":"refund.processed","data":{}}'
        response = self.client.post(
            "/billing/webhooks/paystack/", raw, content_type="application/json",
            HTTP_PAYSTACK_SIGNATURE="t=1,v1=whk_test:" + "0" * 128,
        )
        self.assertEqual(response.status_code, 401)
        task.assert_not_called()


class RefundReconciliationTests(TestCase):
    def setUp(self):
        owner = verified_user(email="refund-owner@example.com", workspace_name="Refund test")
        self.project = create_test_project(owner)
        self.subscription = self.project.subscription
        self.subscription.provider = "direct"
        self.subscription.plan_code = "flex"
        self.subscription.status = "active"
        self.subscription.metadata = {"flex_credits": 10000}
        self.subscription.save(update_fields=["provider", "plan_code", "status", "metadata"])
        self.project.monthly_event_quota = None
        self.project.save(update_fields=["monthly_event_quota"])
        self.record = BillingRecord.objects.create(
            subscription=self.subscription,
            provider="direct",
            external_id="whr_refund_purchase",
            plan_code="flex",
            amount_minor=3000,
            currency="GHS",
            credits_granted=10000,
            status="succeeded",
            occurred_at=timezone.now(),
        )
        self.provider_status = "processed"
        self.refund_amount = 3000

    def provider(self, path, **_kwargs):
        if path.startswith("/transaction/verify/"):
            return {
                "id": 12345, "reference": self.record.external_id,
                "amount": 3000, "currency": "GHS", "status": "reversed",
            }
        if path == "/refund?transaction=12345":
            return [{
                "id": 98765, "transaction": 12345, "reference": "refund_12345",
                "amount": self.refund_amount, "currency": "GHS",
                "status": self.provider_status,
            }]
        raise AssertionError("Unexpected provider lookup: " + path)

    def reconcile(self, amount=3000):
        return reconcile_paystack_refund(
            reference=self.record.external_id, refund_reference="",
            amount_minor=amount, currency="GHS",
        )

    @patch("apps.billing.views._paystack")
    def test_sibling_usage_survives_log_retention_for_refund_review(self, paystack):
        paystack.side_effect = self.provider
        sibling = Project.objects.create(account=self.project.account, name="Sibling")
        UsageMonthly.objects.create(
            project=sibling, period_start=self.record.occurred_at.date().replace(day=1),
            events_ingested=1,
        )
        self.assertEqual(self.reconcile(), "processed")
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_full_unused_flex_refund_deducts_once_and_is_project_scoped(self, paystack):
        paystack.side_effect = self.provider
        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            self.assertEqual(self.reconcile(), "processed")
            self.assertEqual(self.reconcile(), "already")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.project.refresh_from_db()
        self.assertEqual(self.record.status, "refunded")
        self.assertEqual(self.subscription.plan_code, "free")
        self.assertEqual(self.subscription.metadata["flex_credits"], 0)
        self.assertEqual(self.project.monthly_event_quota, 50000)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.entitlement_adjusted)
        self.assertFalse(refund.requires_review)
        self.assertEqual(refund.billing_record_id, self.record.pk)

    @override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True)
    @patch("apps.billing.views._paystack")
    def test_revised_catalog_refunds_verified_legacy_flex_using_only_recorded_grant(self, paystack):
        paystack.side_effect = self.provider
        self.assertIsNone(self.record.reserved_plan)
        self.subscription.metadata = {"flex_credits": 28_000}
        self.subscription.save(update_fields=["metadata"])
        self.assertEqual(self.reconcile(), "processed")
        self.assertEqual(self.reconcile(), "already")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 18_000)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.entitlement_adjusted)
        self.assertFalse(refund.requires_review)

    def test_staging_preflight_only_marks_persisted_flex_grants_provable(self):
        from apps.controlplane.management.commands.preview_staging_billing import (
            _legacy_settled_refund_counts,
        )

        self.assertEqual(_legacy_settled_refund_counts(), {
            "flex_with_recorded_grant": 1,
            "without_authoritative_refund_terms": 0,
        })
        self.record.credits_granted = None
        self.record.save(update_fields=["credits_granted"])
        self.assertEqual(_legacy_settled_refund_counts(), {
            "flex_with_recorded_grant": 0,
            "without_authoritative_refund_terms": 1,
        })

    @override_settings(HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True)
    @patch("apps.billing.views._paystack")
    def test_revised_catalog_refund_does_not_guess_unrecorded_flex_grant(self, paystack):
        paystack.side_effect = self.provider
        self.record.credits_granted = None
        self.record.save(update_fields=["credits_granted"])
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10_000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_full_flex_bulk_refund_reverses_only_its_original_grant(self, paystack):
        from apps.billing.purchase_terms import flex_purchase_terms, snapshot_plan
        from apps.billing.views import _plan_catalog

        with patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}):
            terms = flex_purchase_terms(_plan_catalog()["flex"], 10)
        grant = terms["credits_per_purchase"]
        self.record.reserved_plan = snapshot_plan(terms)
        self.record.amount_minor = terms["amount_minor"]
        self.record.credits_granted = grant
        self.record.save(update_fields=["reserved_plan", "amount_minor", "credits_granted"])
        self.subscription.metadata = {"flex_credits": grant + 100}
        self.subscription.save(update_fields=["metadata"])
        self.refund_amount = terms["amount_minor"]

        def provider(path, **kwargs):
            result = self.provider(path, **kwargs)
            if path.startswith("/transaction/verify/"):
                return {**result, "amount": self.refund_amount}
            return result

        paystack.side_effect = provider
        self.assertEqual(self.reconcile(self.refund_amount), "processed")
        self.assertEqual(self.reconcile(self.refund_amount), "already")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 100)
        self.assertTrue(BillingRefund.objects.get().entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_pending_go_allocation_requires_review_before_revoking_flex(self, paystack):
        paystack.side_effect = self.provider
        now = datetime(2026, 11, 15, tzinfo=UTC)
        self.record.occurred_at = now
        self.record.save(update_fields=["occurred_at"])
        with patch("django.utils.timezone.now", return_value=now):
            grant = reserve(
                allocation_id=uuid4(), workspace_id=self.project.account_id,
                subscription_id=self.subscription.pk, units=1, expires_at=now + timedelta(days=1),
            )
            self.provider_status = "pending"
            self.assertEqual(self.reconcile(), "pending")
            grant.refresh_from_db()
            self.assertIsNone(grant.refund_seal_requested_at)
            self.provider_status = "processed"
            self.assertEqual(self.reconcile(), "processed")
            self.assertEqual(self.reconcile(), "already")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        grant.refresh_from_db()
        self.assertEqual(grant.refund_seal_requested_at, now)
        self.assertIsNone(grant.consumed)
        _settle(self.project.account_id, grant.pk, 0, {})
        self.assertEqual(outstanding_flex_credits(self.subscription.pk), 1)
        with (
            patch("django.utils.timezone.now", return_value=now + timedelta(days=20)),
            self.assertRaisesMessage(GoEscrowConflict, "confirmed refund requires review"),
        ):
            reserve(
                allocation_id=uuid4(), workspace_id=self.project.account_id,
                subscription_id=self.subscription.pk, units=1, expires_at=now + timedelta(days=21),
            )
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)
        refund.requires_review = False
        refund.save(update_fields=["requires_review"])
        self.assertEqual(outstanding_flex_credits(self.subscription.pk), 0)

    @patch("apps.billing.views._paystack")
    def test_pending_and_failed_refunds_do_not_change_credits(self, paystack):
        paystack.side_effect = self.provider
        self.provider_status = "pending"
        self.assertEqual(self.reconcile(), "pending")
        self.provider_status = "failed"
        self.assertEqual(self.reconcile(), "failed")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(self.record.status, "succeeded")
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertFalse(BillingRefund.objects.get().entitlement_adjusted)

    @patch("apps.billing.refunds.Event.objects.filter")
    @patch("apps.billing.views._paystack")
    def test_accepted_events_prevent_automatic_credit_revocation(self, paystack, events):
        paystack.side_effect = self.provider
        events.return_value.exists.return_value = True
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._plan_catalog")
    @patch("apps.billing.views._paystack")
    def test_flex_refund_uses_original_grant_after_catalog_changes(
        self, paystack, plan_catalog
    ):
        paystack.side_effect = self.provider
        plan_catalog.return_value = {
            "flex": {
                "credits_per_purchase": 20000,
                "amount_minor": 3000,
                "currency": "GHS",
            },
        }
        self.subscription.metadata = {"flex_credits": 30000}
        self.subscription.save(update_fields=["metadata"])
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 20000)
        self.assertEqual(self.subscription.plan_code, "flex")
        self.assertTrue(BillingRefund.objects.get().entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_historical_purchase_without_grant_snapshot_requires_review(self, paystack):
        paystack.side_effect = self.provider
        self.record.credits_granted = None
        self.record.save(update_fields=["credits_granted"])
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_multiple_provider_refunds_are_recorded_and_reviewed(self, paystack):
        def provider_with_multiple_refunds(path, **kwargs):
            if path == "/refund?transaction=12345":
                return [
                    {
                        "id": 123, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "failed",
                    },
                    {
                        "id": 456, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "processed",
                    },
                ]
            return self.provider(path, **kwargs)

        paystack.side_effect = provider_with_multiple_refunds
        self.assertEqual(self.reconcile(), "ambiguous")
        self.assertEqual(self.reconcile(), "ambiguous")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(self.record.status, "refunded")
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(BillingRefund.objects.count(), 2)
        self.assertTrue(
            all(refund.requires_review for refund in BillingRefund.objects.all())
        )

    @patch("apps.billing.views._paystack")
    def test_partial_processed_refund_requires_review(self, paystack):
        paystack.side_effect = self.provider
        self.refund_amount = 1000
        self.assertEqual(self.reconcile(amount=1000), "processed")
        self.record.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(self.record.status, "succeeded")
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_newer_purchase_does_not_get_its_credits_revoked(self, paystack):
        paystack.side_effect = self.provider
        BillingRecord.objects.create(
            subscription=self.subscription, provider="direct",
            external_id="whr_newer_purchase", plan_code="flex", amount_minor=3000,
            currency="GHS", status="succeeded",
            occurred_at=timezone.now() + timedelta(seconds=1),
        )
        self.assertEqual(self.reconcile(), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertTrue(BillingRefund.objects.get().requires_review)

    @patch("apps.billing.views._paystack")
    def test_refund_before_charge_confirmation_never_deducts_old_credits(self, paystack):
        paystack.side_effect = self.provider
        self.record.status = BillingRecord.Status.UNVERIFIED
        self.record.save(update_fields=["status"])
        self.assertEqual(self.reconcile(), "processed")
        self.assertEqual(self.reconcile(), "already")
        self.subscription.refresh_from_db()
        self.record.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(self.record.status, "refunded")
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.reconciled)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_team_renewal_refund_preserves_earlier_prepaid_period(self, paystack):
        paystack.side_effect = self.provider
        self.subscription.plan_code = "team"
        self.subscription.current_period_end = timezone.now() + timedelta(days=45)
        self.subscription.metadata = {}
        self.subscription.save(update_fields=["plan_code", "current_period_end", "metadata"])
        self.project.monthly_event_quota = 100000
        self.project.save(update_fields=["monthly_event_quota"])
        self.record.plan_code = "team"
        self.record.amount_minor = 9900
        self.record.save(update_fields=["plan_code", "amount_minor"])
        self.refund_amount = 9900
        BillingRecord.objects.create(
            subscription=self.subscription, provider="direct",
            external_id="whr_prior_team_period", plan_code="team",
            amount_minor=9900, currency="GHS", status="succeeded",
            occurred_at=timezone.now() - timedelta(days=15),
        )

        def team_provider(path, **kwargs):
            response = self.provider(path, **kwargs)
            if path.startswith("/transaction/verify/"):
                response["amount"] = 9900
            return response

        paystack.side_effect = team_provider
        self.assertEqual(self.reconcile(amount=9900), "processed")
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.plan_code, "team")
        self.assertIsNotNone(self.subscription.current_period_end)
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)

    @patch("apps.billing.views._paystack")
    def test_ambiguous_processed_refund_prevents_late_payment_settlement(self, paystack):
        from apps.billing.views import _reconcile_verified_payment

        self.record.status = BillingRecord.Status.UNVERIFIED
        self.record.save(update_fields=["status"])

        def provider_with_multiple_refunds(path, **kwargs):
            if path == "/refund?transaction=12345":
                return [
                    {
                        "id": 11, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "failed",
                    },
                    {
                        "id": 12, "transaction": 12345, "reference": None,
                        "amount": 3000, "currency": "GHS", "status": "processed",
                    },
                ]
            return self.provider(path, **kwargs)

        paystack.side_effect = provider_with_multiple_refunds
        self.assertEqual(self.reconcile(), "ambiguous")
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, BillingRecord.Status.REFUNDED)
        self.assertEqual(
            _reconcile_verified_payment(self.record.external_id), "conflict"
        )
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 10000)
        self.assertEqual(BillingRefund.objects.count(), 2)
        self.assertTrue(
            all(refund.requires_review for refund in BillingRefund.objects.all())
        )

    @patch("apps.billing.views._paystack")
    def test_unknown_transaction_never_queries_provider_or_another_project(self, paystack):
        result = reconcile_paystack_refund(
            reference="whr_other_project", refund_reference="", amount_minor=3000,
            currency="GHS",
        )
        self.assertEqual(result, "unknown")
        paystack.assert_not_called()
