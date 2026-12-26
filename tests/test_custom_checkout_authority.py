"""Isolated Custom commercial authority; provider and runtime evidence are simulated."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier, Event
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.custom_eligibility import custom_commercial_eligible
from apps.billing.custom_periods import (
    active_custom_period,
    legacy_event_purchase_allowed,
    paid_period_state,
    pending_custom_period,
)
from apps.billing.models import (
    CustomCheckoutPolicy,
    CustomCheckoutQuote,
    CustomWorkspacePeriod,
    WorkspaceEnterpriseContract,
    WorkspaceGoAllocation,
)
from apps.billing.pricing_preview_api import pricing_catalog_revision
from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.renewal import checkout_integration_identity
from apps.billing.usd_fx import FX_NAME
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.models import BillingRecord, BillingRefund, ControlToken, ProjectSubscription
from apps.controlplane.passwordless import verified_user
from tests.project_fixtures import create_test_project, grant_test_team
from tests.test_billing_payment_intents import CONFIG, client_for, create_fixture, initialize

RUNTIME = "apps.billing.custom_checkout.checkout_runtime_ready"
RATE = "apps.billing.custom_checkout_api.observed_rate"
INITIALIZE = "apps.billing.custom_checkout_api._paystack"
VERIFY = "apps.billing.views._paystack"
SELECTION = {
    "plan": "custom",
    "event_units": 3_000_000,
    "workspace_projects": 15,
    "retention_days": 120,
    "delivery_capacity_per_second": 100,
}


@skipUnless(connection.vendor == "postgresql", "requires PostgreSQL")
@CONFIG
class CustomCheckoutAuthorityTests(TestCase):
    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.owner, self.project = create_fixture()
        self.client = client_for(self.owner)
        self.prefix = f"/control/v2/projects/{self.project.pk}/billing/"
        self.now = timezone.now()
        self.policy = CustomCheckoutPolicy.objects.create(
            revision=1,
            approval_reference="synthetic-approved-terms",
            approved_at=self.now - timedelta(hours=2),
            effective_from=self.now - timedelta(hours=1),
            effective_until=self.now + timedelta(hours=2),
            catalog_revision=pricing_catalog_revision(),
            terms_version="synthetic-custom-v1",
            settlement_currency="GHS",
            fx_source=FX_NAME,
            tax_mode="included_as_quoted",
            integration_identity=checkout_integration_identity(),
            runtime_manifest_digest="a" * 64,
        )

    def preview(self):
        res = self.client.post(
            self.prefix + "pricing-preview/",
            SELECTION,
            format="json",
            secure=True,
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["amount_cents"], 21250)
        self.assertFalse(res.data["payment_available"])
        return res.data["quote"]

    def quote(self, token=None):
        return self.client.post(
            self.prefix + "custom/quote/",
            {"preview_quote": token or self.preview()},
            format="json",
            secure=True,
        )

    def accepted(self, q, **overrides):
        return {
            "quote_id": q["quote_id"],
            "terms_digest": q["terms_digest"],
            "terms_version": q["terms_version"],
            "expected_amount_minor": q["amount_minor"],
            "currency": "GHS",
            "accepted": True,
            **overrides,
        }

    def intent(self, q, key="stable-custom", **overrides):
        return self.client.post(
            self.prefix + "custom/payment-intent/",
            self.accepted(q, **overrides),
            HTTP_IDEMPOTENCY_KEY=key,
            format="json",
            secure=True,
        )

    def provider_verification(self, charge, **overrides):
        quote = CustomCheckoutQuote.objects.get(intent__charge=charge)
        return {
            "reference": charge.external_id,
            "amount": charge.amount_minor,
            "currency": charge.currency,
            "status": "success",
            "paid_at": quote.intent.created_at.isoformat(),
            **overrides,
        }

    @patch(INITIALIZE)
    @patch(RATE)
    def test_missing_runtime_or_revoked_policy_cannot_fetch_rate_or_initialize(
        self, rate, provider
    ):
        token = self.preview()
        self.assertEqual(self.quote(token).status_code, 503)
        with patch(RUNTIME, return_value=True):
            self.policy.revoked_at = timezone.now()
            self.policy.save(update_fields=["revoked_at"])
            self.assertEqual(self.quote(token).status_code, 503)
        rate.assert_not_called()
        provider.assert_not_called()
        self.assertFalse(CustomCheckoutQuote.objects.exists())
        self.assertFalse(BillingRecord.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_exact_quote_consent_one_initialize_and_verified_pending_capacity(
        self, rate, provider, runtime
    ):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        free_allocation = WorkspaceGoAllocation.objects.create(
            workspace_id=self.project.account_id,
            target_id=uuid4(),
            epoch=1,
            month=self.now.date().replace(day=1),
            source=WorkspaceGoAllocation.Source.FREE,
            expires_at=self.now + timedelta(days=10),
            units=50_000,
            project_ids=[str(self.project.pk)],
        )
        token = self.preview()
        first = self.quote(token)
        self.assertEqual(first.status_code, 201, first.data)
        q = first.data
        self.assertEqual(q["amount_minor"], 212500)
        same = self.quote(token)
        self.assertEqual(same.status_code, 200, same.data)
        self.assertEqual(q, same.data)
        rate.assert_called_once()
        self.assertEqual(self.intent(q, accepted=False).status_code, 400)
        self.assertEqual(self.intent(q, expected_amount_minor=1_000).status_code, 409)
        self.assertEqual(self.intent(q, terms_digest="b" * 64).status_code, 409)
        provider.assert_not_called()
        initial = self.intent(q)
        self.assertEqual(initial.status_code, 201, initial.data)
        self.assertEqual(initial.data["status"], "requires_payment")
        repeat = self.intent(q)
        self.assertEqual(repeat.status_code, 200, repeat.data)
        self.assertEqual(initial.data, repeat.data)
        self.assertEqual(self.intent(q, key="other").status_code, 409)
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["payload"]["amount"], "212500")
        charge = BillingRecord.objects.get()
        self.assertFalse(CustomWorkspacePeriod.objects.exists())
        self.assertEqual(charge.status, BillingRecord.Status.UNVERIFIED)
        # A temporarily lost runtime readiness witness cannot start the clock,
        # but verified funding must remain an exact paid pending receipt.
        runtime.return_value = False
        with patch(VERIFY, return_value=self.provider_verification(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "already")
        period = pending_custom_period(self.project.account_id)
        self.assertIsNotNone(period)
        self.assertIsNone(active_custom_period(self.project.account_id))
        self.assertEqual(period.credit_units, 3_000_000)
        self.assertEqual(period.project_limit, 15)
        self.assertEqual(period.retention_days, 120)
        self.assertEqual(period.delivery_capacity_per_second, 100)
        self.assertIsNone(period.starts_at)
        self.assertIsNone(period.ends_at)
        self.assertIsNone(period.contract_id)
        self.assertFalse(custom_commercial_eligible(self.project, timezone.now()))
        self.assertTrue(
            custom_commercial_eligible(
                self.project,
                timezone.now(),
                pending_period_id=period.pk,
            )
        )
        self.assertFalse(
            custom_commercial_eligible(
                self.project,
                timezone.now(),
                pending_period_id=uuid4(),
            )
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomWorkspacePeriod.objects.filter(pk=period.pk).update(credit_units=9_000_000)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomWorkspacePeriod.objects.filter(pk=period.pk).update(starts_at=timezone.now())
        self.assertEqual(period.activation_deadline - period.verified_at, timedelta(minutes=15))
        self.assertEqual(
            paid_period_state(period, now=period.activation_deadline), "activation_review_required"
        )
        self.assertEqual(period.payload_policy, "payload-64kib-v1")
        self.assertEqual(period.record_id, charge.pk)
        self.assertEqual(CustomWorkspacePeriod.objects.count(), 1)
        self.assertFalse(legacy_event_purchase_allowed(self.project.account_id))
        read = self.client.get(self.prefix + "custom/period/", secure=True)
        self.assertEqual(read.status_code, 200, read.data)
        self.assertEqual(read.data["credit_units"], 3_000_000)
        self.assertFalse(read.data["active"])
        self.assertEqual(read.data["status"], "paid_pending_activation")
        self.assertIsNone(read.data["starts_at"])
        detail = self.client.get(
            self.prefix + f"payment-intents/{initial.data['id']}/",
            secure=True,
        )
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(detail.data["status"], "paid_pending_activation")
        free_allocation.refresh_from_db()
        self.assertIsNone(free_allocation.consumed)
        self.assertIsNone(free_allocation.refund_seal_requested_at)
        self.assertEqual(free_allocation.units, 50_000)
        self.project.subscription.refresh_from_db()
        self.assertNotEqual(self.project.subscription.plan_code, "custom")

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_late_verified_payment_does_not_grant_capacity(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        q = self.quote()
        self.assertEqual(q.status_code, 201, q.data)
        self.assertEqual(self.intent(q.data).status_code, 201)
        charge = BillingRecord.objects.get()
        quote = CustomCheckoutQuote.objects.get()
        with patch(
            VERIFY,
            return_value=self.provider_verification(
                charge,
                paid_at=quote.expires_at.isoformat(),
            ),
        ):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "conflict")
        self.assertFalse(CustomWorkspacePeriod.objects.exists())
        charge.refresh_from_db()
        self.assertEqual(charge.status, BillingRecord.Status.UNVERIFIED)

    @patch(RUNTIME, return_value=True)
    @patch(RATE)
    def test_database_guards_preserve_approved_policy_and_quote(self, rate, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        self.assertEqual(self.quote().status_code, 201)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomCheckoutPolicy.objects.filter(pk=self.policy.pk).update(revision=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomCheckoutQuote.objects.update(amount_minor=1_000)
        self.assertEqual(CustomCheckoutQuote.objects.get().amount_minor, 212500)

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_processed_refund_revokes_only_paid_period_once(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        q = self.quote()
        self.assertEqual(q.status_code, 201, q.data)
        self.assertEqual(self.intent(q.data).status_code, 201)
        charge = BillingRecord.objects.get()
        with patch(VERIFY, return_value=self.provider_verification(charge)):
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
        period = pending_custom_period(self.project.account_id)
        self.assertIsNotNone(period)
        self.assertIsNone(active_custom_period(self.project.account_id))
        refund_status = "pending"

        def provider_refund(path):
            if path.startswith("/transaction/verify/"):
                return {
                    **self.provider_verification(charge),
                    "id": 76543,
                }
            self.assertEqual(path, "/refund?transaction=76543")
            return [
                {
                    "id": 987654,
                    "transaction": 76543,
                    "reference": "synthetic-refund",
                    "amount": charge.amount_minor,
                    "currency": charge.currency,
                    "status": refund_status,
                }
            ]

        def reconcile():
            return reconcile_paystack_refund(
                reference=charge.external_id,
                refund_reference="synthetic-refund",
                amount_minor=charge.amount_minor,
                currency=charge.currency,
            )

        with patch(VERIFY, side_effect=provider_refund):
            self.assertEqual(reconcile(), "pending")
            self.assertIsNotNone(pending_custom_period(self.project.account_id))
            refund_status = "processed"
            self.assertEqual(reconcile(), "processed")
            self.assertEqual(reconcile(), "already")
        period.refresh_from_db()
        charge.refresh_from_db()
        self.assertIsNotNone(period.revoked_at)
        self.assertEqual(charge.status, BillingRecord.Status.REFUNDED)
        self.assertIsNone(pending_custom_period(self.project.account_id))
        self.assertIsNone(active_custom_period(self.project.account_id))
        self.assertFalse(legacy_event_purchase_allowed(self.project.account_id))
        refund = BillingRefund.objects.get()
        self.assertTrue(refund.requires_review)
        self.assertFalse(refund.entitlement_adjusted)
        self.assertEqual(CustomWorkspacePeriod.objects.count(), 1)

    @patch(RUNTIME, return_value=True)
    @patch(RATE)
    def test_owner_session_revoked_during_provider_init_never_discloses_link(self, rate, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        response = self.quote()
        self.assertEqual(response.status_code, 201, response.data)

        def initialize_revoked(path, *, payload):
            ControlToken.objects.filter(pk=self.client.control_token.pk).delete()
            return initialize(path, payload=payload)

        with patch(INITIALIZE, side_effect=initialize_revoked) as provider:
            result = self.intent(response.data)
        self.assertIn(result.status_code, (401, 403, 404))
        provider.assert_called_once()
        charge = BillingRecord.objects.get()
        self.assertEqual(charge.unissued_checkout_identity, "")
        self.assertFalse(CustomWorkspacePeriod.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE)
    @patch(RATE)
    def test_foreign_preview_and_quote_cannot_initialize(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        signed = self.preview()
        q = self.quote(signed)
        self.assertEqual(q.status_code, 201, q.data)
        other = verified_user(email="custom-other@example.invalid", workspace_name="Other")
        project = create_test_project(other)
        client = client_for(other)
        prefix = f"/control/v2/projects/{project.pk}/billing/custom/"
        foreign_preview = client.post(
            prefix + "quote/",
            {"preview_quote": signed},
            format="json",
            secure=True,
        )
        self.assertEqual(foreign_preview.status_code, 404, foreign_preview.data)
        foreign_intent = client.post(
            prefix + "payment-intent/",
            self.accepted(q.data),
            format="json",
            secure=True,
            HTTP_IDEMPOTENCY_KEY="foreign-custom",
        )
        self.assertEqual(foreign_intent.status_code, 404, foreign_intent.data)
        rate.assert_called_once()
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE)
    @patch(RATE)
    def test_stale_fx_or_revoked_approval_refuses_new_charge(self, rate, provider, runtime):
        signed = self.preview()
        rate.return_value = RateObservation(Decimal("10"), self.now - timedelta(hours=37))
        self.assertEqual(self.quote(signed).status_code, 503)
        rate.return_value = RateObservation(Decimal("10"), self.now)
        q = self.quote(signed)
        self.assertEqual(q.status_code, 201, q.data)
        self.policy.revoked_at = timezone.now()
        self.policy.save(update_fields=["revoked_at"])
        self.assertEqual(self.intent(q.data).status_code, 503)
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE)
    @patch(RATE)
    def test_zero_flex_eligible_but_new_balance_refuses_checkout(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        subscription = self.project.subscription
        subscription.plan_code = "flex"
        subscription.provider = ProjectSubscription.Provider.DIRECT
        subscription.status = ProjectSubscription.Status.ACTIVE
        subscription.metadata = {"flex_credits": 0}
        subscription.save(update_fields=["plan_code", "provider", "status", "metadata"])
        q = self.quote()
        self.assertEqual(q.status_code, 201, q.data)
        self.assertTrue(custom_commercial_eligible(self.project, timezone.now()))
        subscription.metadata = {"flex_credits": 1}
        subscription.save(update_fields=["metadata"])
        self.assertEqual(self.intent(q.data).status_code, 503)
        self.assertFalse(custom_commercial_eligible(self.project, timezone.now()))
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE)
    @patch(RATE)
    def test_sibling_cancelled_renewal_and_expired_manual_contract_protected(
        self,
        rate,
        provider,
        runtime,
    ):
        grant_test_team(self.project.account)
        previous = ProjectSubscription.objects.get(
            project__account_id=self.project.account_id,
            plan_code="team",
        )
        previous.status = ProjectSubscription.Status.CANCELLED
        previous.current_period_end = self.now + timedelta(days=1)
        previous.save(update_fields=["status", "current_period_end"])
        signed = self.preview()
        self.assertEqual(self.quote(signed).status_code, 503)
        previous.current_period_end = self.now - timedelta(days=1)
        previous.save(update_fields=["current_period_end"])
        self.assertTrue(custom_commercial_eligible(self.project, timezone.now()))
        WorkspaceEnterpriseContract.objects.create(
            workspace_id=self.project.account_id,
            reference="synthetic-manual-contract",
            approved_at=self.now - timedelta(days=60),
            valid_from=self.now - timedelta(days=60),
            valid_until=self.now - timedelta(days=30),
        )
        self.assertEqual(self.quote(signed).status_code, 503)
        rate.assert_not_called()
        provider.assert_not_called()
        self.assertFalse(BillingRecord.objects.exists())


@skipUnless(connection.vendor == "postgresql", "requires PostgreSQL")
@CONFIG
class ConcurrentCustomAuthorityTests(TransactionTestCase):
    def setUp(self):
        CustomCheckoutAuthorityTests.setUp(self)

    preview = CustomCheckoutAuthorityTests.preview
    quote = CustomCheckoutAuthorityTests.quote
    accepted = CustomCheckoutAuthorityTests.accepted
    provider_verification = CustomCheckoutAuthorityTests.provider_verification

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_concurrent_custom_reservation_and_settlement_one_period(self, rate, provider, runtime):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        quote = self.quote()
        self.assertEqual(quote.status_code, 201, quote.data)
        payload = self.accepted(quote.data)
        credentials = self.client._credentials
        barrier = Barrier(2)

        def post():
            close_old_connections()
            try:
                client = APIClient()
                client.credentials(**credentials)
                barrier.wait(timeout=5)
                reply = client.post(
                    self.prefix + "custom/payment-intent/",
                    payload,
                    HTTP_IDEMPOTENCY_KEY="parallel-custom",
                    format="json",
                    secure=True,
                )
                return reply.status_code, reply.data
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = [f.result(timeout=15) for f in (pool.submit(post), pool.submit(post))]
        self.assertEqual(sorted(code for code, _ in replies), [200, 201], replies)
        self.assertEqual(len({data["reference"] for _, data in replies}), 1)
        provider.assert_called_once()
        charge = BillingRecord.objects.get()
        payment = self.provider_verification(charge)
        barrier = Barrier(2)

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
        self.assertEqual(CustomWorkspacePeriod.objects.count(), 1)
        self.assertEqual(pending_custom_period(self.project.account_id).record_id, charge.pk)
        self.assertIsNone(active_custom_period(self.project.account_id))

    @patch(RUNTIME, return_value=True)
    @patch(INITIALIZE, side_effect=initialize)
    @patch(RATE)
    def test_owner_lock_contention_cannot_create_paid_pending_until_revalidation(
        self,
        rate,
        provider,
        runtime,
    ):
        rate.return_value = RateObservation(Decimal("10"), self.now)
        q = self.quote()
        self.assertEqual(q.status_code, 201, q.data)
        initial = self.client.post(
            self.prefix + "custom/payment-intent/",
            self.accepted(q.data),
            HTTP_IDEMPOTENCY_KEY="owner-race",
            secure=True,
            format="json",
        )
        self.assertEqual(initial.status_code, 201, initial.data)
        charge = BillingRecord.objects.get()
        payment = self.provider_verification(charge)
        held, release = Event(), Event()

        def hold_actor():
            close_old_connections()
            try:
                with transaction.atomic():
                    get_user_model().objects.select_for_update().get(pk=self.owner.pk)
                    held.set()
                    if not release.wait(timeout=10):
                        raise AssertionError("Fixture did not release actor lock.")
            finally:
                connections.close_all()

        with patch(VERIFY, return_value=payment), ThreadPoolExecutor(max_workers=1) as pool:
            holder = pool.submit(hold_actor)
            try:
                self.assertTrue(held.wait(timeout=5))
                self.assertEqual(_reconcile_verified_payment(charge.external_id), "conflict")
                self.assertFalse(CustomWorkspacePeriod.objects.exists())
                charge.refresh_from_db()
                self.assertEqual(charge.status, BillingRecord.Status.UNVERIFIED)
            finally:
                release.set()
                holder.result(timeout=10)
            self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
        self.assertIsNotNone(pending_custom_period(self.project.account_id))
        self.assertIsNone(active_custom_period(self.project.account_id))
        provider.assert_called_once()
