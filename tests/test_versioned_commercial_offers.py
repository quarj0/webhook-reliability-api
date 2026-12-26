"""Synthetic approved offers only; no live catalogue seed or Paystack traffic."""

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import patch
from uuid import UUID

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.test import APIClient

from apps.billing.commercial_offers import StaleCommercialQuote, reserve_consented_charge
from apps.billing.models import CommercialOfferVersion, CommercialQuoteConsent
from apps.billing.tasks import process_paystack_refund
from apps.billing.views import _reconcile_verified_payment
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import BillingRecord, BillingRefund, ControlToken, UserMFA
from apps.controlplane.passwordless import verified_user
from apps.security.mfa import _encrypt
from apps.security.models import WorkspaceSAMLBinding
from apps.security.saml_login import _issue_scoped_token
from apps.webhooks.models import Project
from tests import test_saml_workspace_login as saml_fixture
from tests.project_fixtures import create_test_project

PAYSTACK = "apps.billing.views._paystack"
SECRET = "sk_test_fixture_never_sent"
CONFIG = override_settings(
    PAYSTACK_SECRET_KEY=SECRET,
    PAYSTACK_WEBHOOK_SECRET="",
    HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=False,
)
BASE_TERMS = {
    "schema_version": 1,
    "amount_minor": 870,
    "currency": "GHS",
    "billing_kind": "credits",
    "monthly_event_quota": None,
    "credits_per_purchase": 800,
    "period_days": 0,
}


def create_offer(*, revision=1, terms=None, starts=None, ends=None):
    now = timezone.now()
    return CommercialOfferVersion.objects.create(
        plan_code="flex",
        revision=revision,
        approval_reference=f"private-synthetic-fixture/{revision}",
        approved_at=now - timedelta(hours=3),
        effective_from=starts or now - timedelta(hours=1),
        effective_until=ends or now + timedelta(hours=2),
        consent_version="one-time-synthetic-v1",
        offer_terms=BASE_TERMS if terms is None else terms,
    )


def fixture(email="approved-offer@example.invalid"):
    user = verified_user(email=email, workspace_name="Commercial fixture")
    project = create_test_project(user)
    UserMFA.objects.create(
        user=user,
        confirmed_at=timezone.now(),
        encrypted_secret=_encrypt("ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"),
    )
    return user, project, session_client(user)


def session_client(user):
    token, raw = _issue_control_token(user, mfa_verified=True)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    client.control_token = token
    return client


def offer_url(project):
    return f"/control/v2/projects/{project.pk}/billing/commercial-offers/flex/quote/"


def quote_url(project, quote_id, suffix=""):
    return f"/control/v2/projects/{project.pk}/billing/commercial-quotes/{quote_id}/{suffix}"


def create_quote(client, project):
    response = client.post(offer_url(project), {}, format="json", secure=True)
    assert response.status_code == 200, response.data
    return response.json()


def confirmation(quote):
    return {
        "accepted": True,
        "terms_digest": quote["terms_digest"],
        "currency": quote["terms"]["currency"],
        "expected_amount_minor": quote["terms"]["amount_minor"],
        "consent_version": quote["consent_version"],
    }


def consent(client, project, quote):
    response = client.post(
        quote_url(project, quote["quote_id"], "consent/"),
        confirmation(quote),
        format="json",
        secure=True,
    )
    assert response.status_code == 200, response.data
    return response.json()


def verify_body(record, *, at=None):
    quote = CommercialQuoteConsent.objects.get(record=record)
    return {
        "reference": record.external_id,
        "id": 512,
        "status": "success",
        "amount": record.amount_minor,
        "currency": record.currency,
        "paid_at": (at or quote.authorized_at).isoformat(),
    }


def post_webhook(payload, *, secret=SECRET):
    raw = json.dumps(payload)
    signature = hmac.new(secret.encode(), raw.encode(), hashlib.sha512).hexdigest()
    return APIClient().post(
        reverse("billing-paystack-webhook"),
        raw,
        content_type="application/json",
        secure=True,
        HTTP_X_PAYSTACK_SIGNATURE=signature,
    )


@CONFIG
class CommercialOfferTests(TestCase):
    def setUp(self):
        self.actor, self.project, self.client = fixture()

    @patch(PAYSTACK, side_effect=AssertionError)
    def test_empty_catalog_and_quote_consent_are_non_payable(self, provider):
        self.assertEqual(
            self.client.post(offer_url(self.project), {}, format="json", secure=True).status_code,
            404,
        )
        create_offer()
        quote = create_quote(self.client, self.project)
        self.assertFalse(quote["payment_available"])
        self.assertNotIn("approval_reference", quote)
        self.assertEqual(
            create_quote(self.client, self.project)["quote_id"],
            quote["quote_id"],
        )
        quote_id = quote["quote_id"]
        wrong = self.client.post(
            quote_url(self.project, quote_id, "consent/"),
            {**confirmation(quote), "expected_amount_minor": 100},
            format="json",
            secure=True,
        )
        self.assertEqual(wrong.status_code, 409)
        self.assertIsNone(CommercialQuoteConsent.objects.get(pk=quote_id).consented_at)
        accepted = consent(self.client, self.project, quote)
        self.assertEqual(accepted, consent(self.client, self.project, quote))
        self.assertIsNotNone(accepted["consented_at"])
        self.assertFalse(accepted["payment_available"])
        self.assertFalse(BillingRecord.objects.exists())
        provider.assert_not_called()

    @patch(PAYSTACK, side_effect=AssertionError)
    def test_same_owner_another_project_and_foreign_owner_cannot_read_or_consent(self, provider):
        create_offer()
        quote = create_quote(self.client, self.project)
        _, foreign_project, foreign_client = fixture("foreign-offer@example.invalid")
        quote_id = quote["quote_id"]
        sibling = Project.objects.create(
            account=self.project.account, name="Sibling", slug="sibling"
        )
        self.assertEqual(
            self.client.get(quote_url(sibling, quote_id), secure=True).status_code, 404
        )
        self.assertEqual(
            foreign_client.get(quote_url(foreign_project, quote_id), secure=True).status_code,
            404,
        )
        self.assertEqual(
            foreign_client.post(
                quote_url(self.project, quote_id, "consent/"),
                confirmation(quote),
                format="json",
                secure=True,
            ).status_code,
            404,
        )
        self.assertEqual(
            APIClient().get(quote_url(self.project, quote_id), secure=True).status_code, 401
        )
        legacy = offer_url(self.project).replace("/control/v2/", "/control/v1/")
        self.assertEqual(self.client.post(legacy, {}, format="json", secure=True).status_code, 404)
        provider.assert_not_called()

    def test_stale_and_revoked_consent_never_reserve_a_charge(self):
        old = create_offer()
        quote = create_quote(self.client, self.project)
        with self.assertRaises(PermissionDenied):
            reserve_consented_charge(
                self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token
            )
        consent(self.client, self.project, quote)
        response = self.client.delete(
            quote_url(self.project, quote["quote_id"], "consent/"), secure=True
        )
        self.assertEqual(response.status_code, 200)
        with self.assertRaises(StaleCommercialQuote):
            reserve_consented_charge(
                self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token
            )
        next_quote = create_quote(self.client, self.project)
        consent(self.client, self.project, next_quote)
        new = create_offer(
            revision=2,
            terms={**BASE_TERMS, "amount_minor": 1120},
            starts=old.effective_from + timedelta(minutes=10),
        )
        with self.assertRaises(StaleCommercialQuote):
            reserve_consented_charge(
                self.actor, self.project.pk, next_quote["quote_id"], auth=self.client.control_token
            )
        self.assertEqual(create_quote(self.client, self.project)["offer_revision"], new.revision)
        self.assertFalse(BillingRecord.objects.exists())

    @patch(PAYSTACK, side_effect=AssertionError)
    def test_expired_consent_cannot_reserve_even_if_offer_is_still_current(self, provider):
        create_offer()
        quote = create_quote(self.client, self.project)
        consent(self.client, self.project, quote)
        expires = CommercialQuoteConsent.objects.get(pk=quote["quote_id"]).expires_at
        with patch("apps.billing.commercial_offers.timezone.now", return_value=expires):
            with self.assertRaises(StaleCommercialQuote):
                reserve_consented_charge(
                    self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token
                )
            expired = self.client.post(
                quote_url(self.project, quote["quote_id"], "consent/"),
                confirmation(quote),
                format="json",
                secure=True,
            )
        self.assertEqual(expired.status_code, 409)
        self.assertEqual(BillingRecord.objects.count(), 0)
        provider.assert_not_called()

    def test_expired_latest_offer_does_not_fall_back(self):
        old = create_offer()
        create_offer(
            revision=2,
            starts=old.effective_from + timedelta(minutes=1),
            ends=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(
            self.client.post(offer_url(self.project), {}, format="json", secure=True).status_code,
            404,
        )

    def test_verified_same_reference_settles_original_price_and_refunds_once(self):
        original = create_offer()
        quote = create_quote(self.client, self.project)
        consent(self.client, self.project, quote)
        record = reserve_consented_charge(
            self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token
        )
        self.assertEqual(
            reserve_consented_charge(
                self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token
            ).pk,
            record.pk,
        )
        create_offer(
            revision=2,
            terms={**BASE_TERMS, "amount_minor": 950, "credits_per_purchase": 1490},
            starts=original.effective_from + timedelta(minutes=2),
        )
        verify = verify_body(record)
        event = {"event": "charge.success", "data": {"reference": record.external_id}}
        with patch(PAYSTACK, return_value=verify) as provider:
            self.assertEqual(post_webhook(event, secret="wrong-fixture-secret").status_code, 401)
            provider.assert_not_called()
            self.assertEqual(post_webhook(event).status_code, 200)
            self.assertEqual(post_webhook(event).status_code, 200)
            provider.assert_called_once()
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)
        self.assertEqual(record.credits_granted, 800)
        self.assertEqual(record.amount_minor, 870)
        self.assertEqual(BillingRecord.objects.count(), 1)
        fixture_refund = {
            "id": 1234,
            "transaction": 512,
            "amount": 870,
            "currency": "GHS",
            "reference": "synthetic-refund",
            "status": "processed",
        }
        refund_event = {
            "event": "refund.processed",
            "data": {
                "transaction_reference": record.external_id,
                "amount": 870,
                "currency": "GHS",
                "refund_reference": "synthetic-refund",
            },
        }

        def fetched(path):
            return [fixture_refund] if path.startswith("/refund?") else verify

        with (
            patch(PAYSTACK, side_effect=fetched),
            patch.object(process_paystack_refund, "delay", side_effect=process_paystack_refund.run),
        ):
            self.assertEqual(post_webhook(refund_event).status_code, 200)
            self.assertEqual(post_webhook(refund_event).status_code, 200)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.REFUNDED)
        self.assertEqual(BillingRefund.objects.filter(billing_record=record).count(), 1)

    def test_out_of_window_missing_timestamp_wrong_provider_and_wrong_amount_cannot_grant(self):
        create_offer()
        quote = create_quote(self.client, self.project)
        consent(self.client, self.project, quote)
        record = reserve_consented_charge(
            self.actor, self.project.pk, quote["quote_id"], auth=self.client.control_token
        )
        authoritative = CommercialQuoteConsent.objects.get(record=record)
        for override in (
            {"paid_at": authoritative.expires_at.isoformat()},
            {"paid_at": None},
            {"paid_at": (authoritative.authorized_at - timedelta(seconds=1)).isoformat()},
            {"paid_at": authoritative.authorized_at.replace(tzinfo=None).isoformat()},
            {"amount": record.amount_minor + 1},
            {"currency": "USD"},
            {"reference": "unrelated-reference"},
        ):
            with (
                self.subTest(override=override),
                patch(
                    PAYSTACK,
                    return_value={**verify_body(record), **override},
                ),
            ):
                self.assertIn(
                    _reconcile_verified_payment(record.external_id), {"mismatch", "conflict"}
                )
                record.refresh_from_db()
                self.assertIsNone(record.credits_granted)
        with (
            self.settings(PAYSTACK_SECRET_KEY="new-wrong-integration"),
            patch(PAYSTACK, return_value=verify_body(record)),
        ):
            self.assertEqual(_reconcile_verified_payment(record.external_id), "conflict")
        self.assertIsNone(record.credits_granted)


    def test_mutation_rechecks_persisted_authority_after_entering_transaction(self):
        create_offer()
        quote = create_quote(self.client, self.project)
        quote_id = quote["quote_id"]
        token_id = self.client.control_token.pk

        def revoke_after_workspace_lock(account_id, **kwargs):
            lock_workspace(account_id, **kwargs)
            ControlToken.objects.filter(pk=token_id).update(
                revoked_at=timezone.now(), is_active=False
            )

        with patch(
            "apps.billing.session_authority.lock_workspace", side_effect=revoke_after_workspace_lock
        ):
            denied = self.client.post(
                quote_url(self.project, quote_id, "consent/"),
                confirmation(quote), format="json", secure=True,
            )
            self.assertEqual(denied.status_code, 401, denied.data)
        self.assertIsNone(CommercialQuoteConsent.objects.get(pk=quote_id).consented_at)
        consent(self.client, self.project, quote)
        with patch(
            "apps.billing.session_authority.lock_workspace", side_effect=revoke_after_workspace_lock
        ):
            denied = self.client.delete(quote_url(self.project, quote_id, "consent/"), secure=True)
            self.assertEqual(denied.status_code, 401, denied.data)
            with self.assertRaises(AuthenticationFailed):
                reserve_consented_charge(
                    self.actor, self.project.pk, quote_id, auth=self.client.control_token
                )
        unchanged = CommercialQuoteConsent.objects.get(pk=quote_id)
        self.assertIsNone(unchanged.revoked_at)
        self.assertIsNone(unchanged.record_id)
        self.assertFalse(BillingRecord.objects.exists())


@CONFIG
class CommercialOfferPostgresTests(TransactionTestCase):
    def test_offer_and_consent_evidence_are_immutable_and_reservation_is_unique(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL locks and immutable-evidence trigger")
        actor, project, client = fixture()
        offer = create_offer()
        quote = create_quote(client, project)
        consent(client, project, quote)
        quote_id = UUID(quote["quote_id"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            CommercialOfferVersion.objects.filter(pk=offer.pk).update(
                offer_terms={**BASE_TERMS, "amount_minor": 101},
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            offer.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CommercialQuoteConsent.objects.filter(pk=quote_id).update(
                terms_digest="0" * 64,
            )
        barrier = Barrier(2)

        def reserve():
            try:
                barrier.wait(timeout=10)
                return reserve_consented_charge(
                    actor, project.pk, quote_id, auth=client.control_token
                ).pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(reserve), pool.submit(reserve)
            self.assertEqual(first.result(timeout=15), second.result(timeout=15))
        self.assertEqual(BillingRecord.objects.count(), 1)
        record = BillingRecord.objects.get()
        verification_gate = Barrier(2)
        verified = verify_body(record)

        def verify(_path):
            verification_gate.wait(timeout=10)
            return verified

        def settle():
            try:
                return _reconcile_verified_payment(record.external_id)
            finally:
                connections.close_all()

        with patch(PAYSTACK, side_effect=verify), ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(settle), pool.submit(settle)
            self.assertCountEqual(
                [first.result(timeout=15), second.result(timeout=15)],
                ["succeeded", "already"],
            )
        record.refresh_from_db()
        self.assertEqual(record.credits_granted, 800)


    def test_pending_workspace_lock_cannot_persist_quote_after_revocation_or_expiry(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL workspace lock contention.")
        actor, project, _ = fixture()
        create_offer()
        for revoked in (True, False):
            client = session_client(actor)
            reached = Event()

            def wait_workspace(account_id, *, reached=reached, **kwargs):
                reached.set()
                return lock_workspace(account_id, **kwargs)

            def issue(client=client):
                try:
                    response = client.post(offer_url(project), {}, format="json", secure=True)
                    return response.status_code, response.data
                finally:
                    connections.close_all()

            with (
                patch("apps.billing.session_authority.lock_workspace", side_effect=wait_workspace),
                patch(PAYSTACK, side_effect=AssertionError) as provider,
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                with transaction.atomic():
                    lock_workspace(project.account_id)
                    result = pool.submit(issue)
                    self.assertTrue(reached.wait(5))
                    self.assertFalse(result.done())
                    changes = (
                        {"is_active": False, "revoked_at": timezone.now()} if revoked
                        else {"expires_at": timezone.now() - timedelta(seconds=1)}
                    )
                    ControlToken.objects.filter(pk=client.control_token.pk).update(**changes)
                status, body = result.result(10)
                self.assertEqual(status, 401, body)
                provider.assert_not_called()
            self.assertFalse(CommercialQuoteConsent.objects.exists())
            self.assertFalse(BillingRecord.objects.exists())


configured = saml_fixture.configured


@pytest.mark.django_db
def test_quote_session_binding_revoked_after_authentication_and_exact_workspace(configured):
    _, _, project, other, owner, *_ = configured
    binding = WorkspaceSAMLBinding.objects.get(membership=owner)
    raw = _issue_scoped_token(binding, None)["token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    with CONFIG:
        create_offer()
        quote = create_quote(client, project)
        wrong_scope = client.post(offer_url(other), {}, format="json", secure=True)
        assert wrong_scope.status_code == 403

        def invalidate_after_workspace_lock(account_id, **kwargs):
            lock_workspace(account_id, **kwargs)
            WorkspaceSAMLBinding.objects.filter(pk=binding.pk).update(
                invalidated_at=timezone.now()
            )

        with patch(
            "apps.billing.session_authority.lock_workspace",
            side_effect=invalidate_after_workspace_lock,
        ):
            response = client.post(
                quote_url(project, quote["quote_id"], "consent/"),
                confirmation(quote), format="json", secure=True,
            )
        assert response.status_code == 401, response.data
        assert CommercialQuoteConsent.objects.get(pk=quote["quote_id"]).consented_at is None
        assert not BillingRecord.objects.exists()
