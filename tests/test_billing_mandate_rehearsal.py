"""Synthetic policy only. No provider, ledger coupling, intake, or real balance use."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.billing.mandate_rehearsal import (
    approve_preview,
    policy_digest,
    rehearse_reservation,
    withdraw_preview,
)
from apps.billing.models import (
    MandateRehearsalPolicy,
    MandateRehearsalReservation,
    WorkspaceGoAllocation,
)
from apps.controlplane.models import BillingRecord, BillingRefund
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Project, UsageMonthly
from tests.project_fixtures import create_test_project


def policy(purpose="metered", revision=1, *, starts=None, expires=None):
    now = timezone.now()
    details = (
        {"approved_rate_version": "synthetic-only-v1"}
        if purpose == "metered"
        else {"monthly_amount_minor": 80, "cycle_days": 30}
    )
    return MandateRehearsalPolicy.objects.create(
        purpose=purpose,
        revision=revision,
        approval_reference=f"synthetic/{revision}",
        legal_version="draft-synthetic",
        starts_at=starts or now - timedelta(days=1),
        expires_at=expires or now + timedelta(days=120),
        terms={
            "schema_version": 1,
            "currency": "GHS",
            "window_kind": "calendar_month_utc",
            "max_window_minor": 150,
            "max_item_minor": 80,
            **details,
        },
    )


def fixture(email="owner-rehearsal@example.invalid"):
    actor = verified_user(email=email, workspace_name="Mandate rehearsal")
    return actor, create_test_project(actor)


def approve(actor, project, terms, **kwargs):
    payload = {
        "purpose": terms.purpose,
        "request_id": uuid4(),
        "digest": policy_digest(terms),
        "legal_version": terms.legal_version,
        "cap_minor": 100,
        "currency": "GHS",
        "accepted": True,
        **kwargs,
    }
    return approve_preview(actor, project.pk, **payload)


def reserve(actor, project, receipt, amount, key=None):
    return rehearse_reservation(
        actor,
        project.pk,
        receipt.pk,
        request_id=key or uuid4(),
        maximum_minor=amount,
    )


class MandateRehearsalTests(TestCase):
    def setUp(self):
        self.actor, self.project = fixture()
        transport = patch("apps.billing.views._paystack", side_effect=AssertionError)
        self.provider = transport.start()
        self.addCleanup(transport.stop)

    def tearDown(self):
        self.provider.assert_not_called()
        self.assertEqual(BillingRecord.objects.count(), 0)
        self.assertEqual(BillingRefund.objects.count(), 0)
        self.assertEqual(WorkspaceGoAllocation.objects.count(), 0)
        self.assertEqual(UsageMonthly.objects.count(), 0)

    def test_explicit_authorization_terms_and_idempotency(self):
        no_offer = {
            "purpose": "metered",
            "request_id": uuid4(),
            "digest": "0" * 64,
            "legal_version": "missing",
            "cap_minor": 100,
            "currency": "GHS",
            "accepted": True,
        }
        with self.assertRaises(NotFound):
            approve_preview(self.actor, self.project.pk, **no_offer)
        terms = policy()
        for invalid in (
            {"accepted": False},
            {"cap_minor": 151},
            {"currency": "USD"},
            {"legal_version": "older"},
            {"digest": "0" * 64},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                approve(self.actor, self.project, terms, **invalid)
        request_id = uuid4()
        receipt = approve(self.actor, self.project, terms, request_id=request_id)
        self.assertEqual(
            approve(self.actor, self.project, terms, request_id=request_id).pk, receipt.pk
        )
        with self.assertRaises(ValidationError):
            approve(self.actor, self.project, terms, request_id=request_id, cap_minor=101)

    def test_shared_cap_not_reset_by_project_or_new_consent_and_duplicate_is_free(self):
        terms = policy()
        first = approve(self.actor, self.project, terms)
        key = uuid4()
        reservation = reserve(self.actor, self.project, first, 65, key)
        self.assertEqual(reserve(self.actor, self.project, first, 65, key).pk, reservation.pk)
        other = Project.objects.create(account=self.project.account, name="Second", slug="second")
        second = approve(self.actor, other, terms, cap_minor=150)
        with self.assertRaises(ValidationError):
            reserve(self.actor, other, second, 65, key)
        with self.assertRaises(PermissionDenied):
            reserve(self.actor, other, second, 36)
        self.assertEqual(reserve(self.actor, other, second, 35).window_id, reservation.window_id)
        self.assertEqual(MandateRehearsalReservation.objects.count(), 2)

    def test_exact_scope_and_cancelled_retry_cannot_be_a_late_new_reservation(self):
        terms = policy()
        receipt = approve(self.actor, self.project, terms)
        key = uuid4()
        one = reserve(self.actor, self.project, receipt, 80, key)
        other_actor, other_project = fixture("foreign-rehearsal@example.invalid")
        with self.assertRaises(NotFound):
            reserve(other_actor, other_project, receipt, 80, key)
        with self.assertRaises(NotFound):
            withdraw_preview(other_actor, self.project.pk, receipt.pk)
        original_cancel = withdraw_preview(self.actor, self.project.pk, receipt.pk).revoked_at
        self.assertEqual(
            withdraw_preview(self.actor, self.project.pk, receipt.pk).revoked_at,
            original_cancel,
        )
        with patch(
            "apps.billing.mandate_rehearsal.timezone.now",
            return_value=timezone.now() + timedelta(days=35),
        ):
            original = reserve(self.actor, self.project, receipt, 80, key)
            self.assertEqual(original.pk, one.pk)
            self.assertEqual(original.cancelled_at, original_cancel)
            with self.assertRaises(PermissionDenied):
                reserve(self.actor, self.project, receipt, 80)

    def test_stale_policy_never_reopens_by_falling_back(self):
        older = policy()
        receipt = approve(self.actor, self.project, older)
        newer = policy(
            revision=2,
            starts=older.starts_at + timedelta(minutes=1),
            expires=timezone.now() - timedelta(seconds=1),
        )
        with self.assertRaises(PermissionDenied):
            reserve(self.actor, self.project, receipt, 10)
        with self.assertRaises(NotFound):
            approve(self.actor, self.project, newer)

    def test_recurring_requires_separate_exact_amount_and_current_team_cycle(self):
        terms = policy("recurring")
        receipt = approve(self.actor, self.project, terms)
        with self.assertRaises(ValidationError):
            reserve(self.actor, self.project, receipt, 79)
        with self.assertRaises(PermissionDenied):
            reserve(self.actor, self.project, receipt, 80)
        sub = self.project.subscription
        sub.plan_code = "team"
        sub.status = sub.Status.ACTIVE
        sub.provider = sub.Provider.DIRECT
        sub.current_period_end = timezone.now() + timedelta(days=20)
        sub.metadata = {
            "team_period_start": (sub.current_period_end - timedelta(days=30)).isoformat()
        }
        sub.save()
        key = uuid4()
        first = reserve(self.actor, self.project, receipt, 80, key)
        self.assertEqual(reserve(self.actor, self.project, receipt, 80, key).pk, first.pk)
        withdraw_preview(self.actor, self.project.pk, receipt.pk)
        replacement = approve(self.actor, self.project, terms)
        with self.assertRaises(PermissionDenied):
            reserve(self.actor, self.project, replacement, 80)
        next_period = sub.current_period_end + timedelta(seconds=1)
        sub.current_period_end += timedelta(days=30)
        sub.save(update_fields=["current_period_end"])
        with patch("apps.billing.mandate_rehearsal.timezone.now", return_value=next_period):
            second = reserve(self.actor, self.project, replacement, 80)
        self.assertNotEqual(first.renewal_cycle_start, second.renewal_cycle_start)


class MandateRehearsalPostgresTests(TransactionTestCase):
    def test_real_concurrent_cap_and_append_only_approved_policy(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL workspace lock and policy trigger")
        actor, project = fixture()
        terms = policy()
        receipt = approve(actor, project, terms)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MandateRehearsalPolicy.objects.filter(pk=terms.pk).update(legal_version="rewritten")
        barrier = Barrier(2)

        def attempt():
            try:
                barrier.wait(timeout=10)
                return reserve(actor, project, receipt, 65).pk
            except PermissionDenied:
                return None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(attempt), pool.submit(attempt)
            actual = first.result(timeout=15), second.result(timeout=15)
        self.assertEqual(sum(item is not None for item in actual), 1)
        self.assertEqual(MandateRehearsalReservation.objects.count(), 1)
        self.assertEqual(BillingRecord.objects.count(), 0)
