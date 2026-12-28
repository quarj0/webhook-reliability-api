"""Actual PostgreSQL authority with mocked FX/provider/runtime, never a real payment."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.event_plan_authority import (
    event_plan_legacy_purchase_allowed,
    event_plan_purchase_state,
)
from apps.billing.models import (
    CustomWorkspacePeriod,
    EventPlanCheckoutPolicy,
    EventPlanCheckoutQuote,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from apps.billing.pricing_preview_api import pricing_catalog_revision
from apps.billing.purchase_terms import record_plan
from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.renewal import checkout_integration_identity
from apps.billing.usd_fx import FX_NAME
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.account_erasure import unsettled_go_escrow
from apps.controlplane.models import BillingRecord, BillingRefund
from apps.controlplane.passwordless import verified_user
from tests.project_fixtures import create_test_project
from tests.test_billing_payment_intents import CONFIG, FLEX, client_for, create_fixture, initialize

RUNTIME = "apps.billing.event_plan_authority.event_plan_checkout_runtime_ready"
RATE = "apps.billing.event_plan_api.observed_rate"
INITIALIZE = "apps.billing.event_plan_api._paystack"
VERIFY = "apps.billing.views._paystack"


class EventPlanFixture:
    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.owner, self.project = create_fixture()
        self.client = client_for(self.owner)
        self.now = timezone.now()
        self.prefix = f"/control/v2/projects/{self.project.pk}/billing/"
        for plan in ("flex", "team"):
            EventPlanCheckoutPolicy.objects.create(
                plan_code=plan, revision=1, approval_reference=f"synthetic-{plan}-terms",
                approved_at=self.now - timedelta(hours=2),
                effective_from=self.now - timedelta(hours=1),
                effective_until=self.now + timedelta(hours=2),
                catalog_revision=pricing_catalog_revision(),
                terms_version=f"synthetic-{plan}-v2", settlement_currency="GHS",
                fx_source=FX_NAME, tax_mode="included_as_quoted",
                integration_identity=checkout_integration_identity(),
                runtime_manifest_digest="b" * 64,
            )

    def preview(self, plan, units):
        return self.client.post(
            self.prefix + "pricing-preview/",
            {"plan": plan, "event_units": units}, format="json", secure=True,
        )

    def quote(self, plan="flex", units=100_000, *, token=None):
        if token is None:
            preview = self.preview(plan, units)
            self.assertEqual(preview.status_code, 200, preview.data)
            self.assertFalse(preview.data["payment_available"])
            token = preview.data["quote"]
        return self.client.post(
            self.prefix + "event-plans/quote/", {"preview_quote": token},
            format="json", secure=True,
        )

    def accept(self, q, **overrides):
        return {
            "quote_id": q["quote_id"], "terms_digest": q["terms_digest"],
            "terms_version": q["terms_version"], "expected_amount_minor": q["amount_minor"],
            "currency": "GHS", "accepted": True, **overrides,
        }

    def pay(self, q, key="stable-v2", **overrides):
        return self.client.post(
            self.prefix + "event-plans/payment-intent/", self.accept(q, **overrides),
            format="json", secure=True, HTTP_IDEMPOTENCY_KEY=key,
        )

    def verified_payment(self, charge, **overrides):
        quote = EventPlanCheckoutQuote.objects.get(intent__charge=charge)
        return {
            "reference": charge.external_id, "amount": charge.amount_minor,
            "currency": charge.currency, "status": "success",
            "paid_at": quote.intent.created_at.isoformat(), **overrides,
        }


@skipUnless(connection.vendor == "postgresql", "requires PostgreSQL")
@CONFIG
class EventPlanCheckoutAuthorityTests(EventPlanFixture, TestCase):
    @patch(INITIALIZE)
    @patch(RATE)
    def test_missing_runtime_or_policy_never_fetches_fx_or_provider(self, rate, provider):
        token = self.preview("flex", 25_000).data["quote"]
        self.assertEqual(self.quote(token=token).status_code, 503)
        with patch(RUNTIME, return_value=True):
            EventPlanCheckoutPolicy.objects.filter(plan_code="flex").update(
                revoked_at=timezone.now(),
            )
            self.assertEqual(self.quote(token=token).status_code, 503)
        rate.assert_not_called()
        provider.assert_not_called()
        self.assertFalse(EventPlanCheckoutQuote.objects.exists())
        self.assertFalse(BillingRecord.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE)
    @patch(RATE)
    def test_all_exact_flex_packs_and_team_marginal_bands(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        for plan, units, usd_cents in (
            ("flex", 25_000, 500), ("flex", 100_000, 1250),
            ("flex", 250_000, 2450), ("flex", 1_000_000, 6200),
            ("team", 250_000, 3500), ("team", 1_000_000, 5750),
            ("team", 5_000_000, 17750), ("team", 10_000_000, 27750),
        ):
            with self.subTest(plan=plan, units=units):
                q = self.quote(plan, units)
                self.assertEqual(q.status_code, 201, q.data)
                self.assertEqual(q.data["amount_usd_cents"], usd_cents)
                self.assertEqual(q.data["amount_minor"], usd_cents * 10)
                self.assertEqual(q.data["selection"]["capacity_units"], units)
                self.assertEqual(q.data["selection"]["credit_unit_policy_id"], "payload-64kib-v1")
        self.assertEqual(self.preview("flex", 30_000).status_code, 422)
        self.assertEqual(self.preview("team", 10_000_001).status_code, 422)
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_verified_flex_funding_pending_without_reinterpreting_old_lot(
        self, rate, provider, runtime,
    ):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        subscription = self.project.subscription
        subscription.plan_code = "flex"
        subscription.provider = "direct"
        subscription.metadata = {"flex_credits": 1234}
        subscription.save(update_fields=["plan_code", "provider", "metadata"])
        old = WorkspaceGoAllocation.objects.create(
            workspace_id=self.project.account_id, subscription=subscription,
            target_id=uuid4(), epoch=1, month=self.now.date().replace(day=1),
            source=WorkspaceGoAllocation.Source.FLEX, expires_at=self.now + timedelta(days=10),
            units=1234, project_ids=[str(self.project.pk)],
        )
        token = self.preview("flex", 100_000).data["quote"]
        q = self.quote(token=token)
        self.assertEqual(q.status_code, 201, q.data)
        self.assertEqual(self.quote(token=token).data, q.data)
        rate.assert_called_once()
        self.assertEqual(self.pay(q.data, accepted=False).status_code, 400)
        self.assertEqual(self.pay(q.data, expected_amount_minor=100).status_code, 409)
        self.assertEqual(self.pay(q.data, terms_digest="a" * 64).status_code, 409)
        provider.assert_not_called()
        first = self.pay(q.data)
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data["status"], "requires_payment")
        self.assertEqual(self.pay(q.data).data, first.data)
        self.assertEqual(self.pay(q.data, key="second").status_code, 409)
        provider.assert_called_once()
        charge = BillingRecord.objects.get()
        self.assertRegex(charge.external_id, r"^whr-plan-v2-[0-9a-f]{32}$")
        self.assertEqual(charge.purchase_terms["version"], 2)
        self.assertIsNone(record_plan(charge, lambda: {}))
        self.assertFalse(EventPlanPurchase.objects.exists())
        runtime.return_value = False
        with patch(VERIFY, return_value=self.verified_payment(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "already")
        purchase = EventPlanPurchase.objects.get()
        self.assertEqual(purchase.credit_units, 100_000)
        self.assertEqual(purchase.plan_code, "flex")
        self.assertIsNone(purchase.activated_at)
        self.assertIsNone(purchase.period_starts_at)
        self.assertIsNone(purchase.period_ends_at)
        self.assertEqual(event_plan_purchase_state(purchase), "paid_pending_activation")
        self.assertEqual(
            event_plan_purchase_state(purchase, now=purchase.activation_deadline),
            "activation_review_required",
        )
        self.assertFalse(event_plan_legacy_purchase_allowed(self.project.account_id))
        subscription.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual(subscription.metadata["flex_credits"], 1234)
        self.assertEqual(old.units, 1234)
        self.assertIsNone(old.consumed)
        self.assertIsNone(old.refund_seal_requested_at)
        self.assertFalse(CustomWorkspacePeriod.objects.exists())
        read = self.client.get(
            self.prefix + f"payment-intents/{first.data['id']}/", secure=True,
        )
        self.assertEqual(read.data["status"], "paid_pending_activation")
        self.assertEqual(read.data["purchase_id"], str(purchase.pk))
        self.assertTrue(unsettled_go_escrow([self.project.account_id], allow_bound_go=True))
        receipt = self.client.get(
            self.prefix + f"event-plans/purchases/{purchase.pk}/", secure=True,
        )
        self.assertEqual(receipt.status_code, 200, receipt.data)
        self.assertEqual(receipt.data["activation_status"], "paid_pending_activation")
        self.assertIsNone(receipt.data["activated_at"])
        runtime.return_value = True
        self.assertIn(self.quote("team", 250_000).status_code, (409, 503))
        legacy = self.client.post(
            self.prefix + "payment-intents/", FLEX,
            format="json", secure=True, HTTP_IDEMPOTENCY_KEY="legacy-after-new",
        )
        self.assertIn(legacy.status_code, (400, 403, 409))
        self.assertEqual(BillingRecord.objects.count(), 1)

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_team_clock_waits_and_refund_stops_exact_purchase(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        q = self.quote("team", 5_000_000)
        self.assertEqual(q.status_code, 201, q.data)
        self.assertEqual(q.data["amount_minor"], 177500)
        initial = self.pay(q.data)
        self.assertEqual(initial.status_code, 201, initial.data)
        charge = BillingRecord.objects.get()
        with patch(VERIFY, return_value=self.verified_payment(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
        purchase = EventPlanPurchase.objects.get()
        self.assertEqual(purchase.credit_units, 5_000_000)
        self.assertIsNone(purchase.activated_at)
        self.assertIsNone(purchase.period_starts_at)
        self.assertIsNone(purchase.period_ends_at)
        self.project.subscription.refresh_from_db()
        self.assertNotEqual(self.project.subscription.plan_code, "team")
        with self.assertRaises(IntegrityError), transaction.atomic():
            EventPlanPurchase.objects.filter(pk=purchase.pk).update(credit_units=6_000_000)
        with self.assertRaises(IntegrityError), transaction.atomic():
            EventPlanPurchase.objects.filter(pk=purchase.pk).update(activated_at=timezone.now())

        status = "pending"

        def provider_refund(path):
            if path.startswith("/transaction/verify/"):
                return {**self.verified_payment(charge), "id": 87654}
            self.assertEqual(path, "/refund?transaction=87654")
            return [{
                "id": 987654, "transaction": 87654, "reference": "synthetic-v2-refund",
                "amount": charge.amount_minor, "currency": "GHS", "status": status,
            }]

        def refund():
            return reconcile_paystack_refund(
                reference=charge.external_id, refund_reference="synthetic-v2-refund",
                amount_minor=charge.amount_minor, currency="GHS",
            )

        with patch(VERIFY, side_effect=provider_refund):
            self.assertEqual(refund(), "pending")
            purchase.refresh_from_db()
            self.assertIsNone(purchase.revoked_at)
            status = "processed"
            self.assertEqual(refund(), "processed")
            self.assertEqual(refund(), "already")
        purchase.refresh_from_db()
        charge.refresh_from_db()
        self.assertEqual(purchase.revoked_at, purchase.seal_requested_at)
        self.assertIsNotNone(purchase.revoked_at)
        self.assertEqual(charge.status, BillingRecord.Status.REFUNDED)
        self.assertTrue(BillingRefund.objects.get().requires_review)
        self.assertFalse(BillingRefund.objects.get().entitlement_adjusted)

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_foreign_quote_and_stale_settlement_fail_closed(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        token = self.preview("flex", 25_000).data["quote"]
        q = self.quote(token=token)
        self.assertEqual(q.status_code, 201, q.data)
        other = verified_user(email="other-v2@example.invalid", workspace_name="Other")
        foreign = create_test_project(other)
        client = client_for(other)
        prefix = f"/control/v2/projects/{foreign.pk}/billing/event-plans/"
        self.assertEqual(client.post(
            prefix + "quote/", {"preview_quote": token}, format="json", secure=True,
        ).status_code, 404)
        self.assertEqual(client.post(
            prefix + "payment-intent/", self.accept(q.data), format="json", secure=True,
            HTTP_IDEMPOTENCY_KEY="foreign-plan",
        ).status_code, 404)
        self.assertEqual(self.pay(q.data).status_code, 201)
        provider.assert_called_once()
        charge = BillingRecord.objects.get()
        quote = EventPlanCheckoutQuote.objects.get()
        with patch(VERIFY, return_value=self.verified_payment(
            charge, paid_at=quote.expires_at.isoformat(),
        )):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "conflict")
        self.assertFalse(EventPlanPurchase.objects.exists())
        charge.refresh_from_db()
        self.assertEqual(charge.status, BillingRecord.Status.UNVERIFIED)


@skipUnless(connection.vendor == "postgresql", "requires PostgreSQL")
@CONFIG
class ConcurrentEventPlanCheckoutTests(EventPlanFixture, TransactionTestCase):
    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_parallel_v2_reservation_and_verification_one_purchase(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        quote = self.quote()
        self.assertEqual(quote.status_code, 201, quote.data)
        payload, credentials = self.accept(quote.data), self.client._credentials
        barrier = Barrier(2)

        def post():
            close_old_connections()
            try:
                client = APIClient()
                client.credentials(**credentials)
                barrier.wait(timeout=5)
                res = client.post(
                    self.prefix + "event-plans/payment-intent/", payload,
                    format="json", secure=True, HTTP_IDEMPOTENCY_KEY="parallel-v2",
                )
                return res.status_code, res.data
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = [f.result(timeout=15) for f in (pool.submit(post), pool.submit(post))]
        self.assertEqual(sorted(code for code, _ in replies), [200, 201], replies)
        self.assertEqual(len({data["reference"] for _, data in replies}), 1)
        provider.assert_called_once()
        charge = BillingRecord.objects.get()
        payment, barrier = self.verified_payment(charge), Barrier(2)

        def verify():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                return _reconcile_verified_payment(charge.external_id)
            finally:
                connections.close_all()

        with patch(VERIFY, return_value=payment), ThreadPoolExecutor(max_workers=2) as pool:
            replies = [f.result(timeout=15) for f in (pool.submit(verify), pool.submit(verify))]
        self.assertEqual(sorted(replies), ["already", "succeeded"])
        self.assertEqual(EventPlanPurchase.objects.count(), 1)
        self.assertIsNone(EventPlanPurchase.objects.get().activated_at)
