"""No real checkout requests or settlement events leave the private fixture."""

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import BillingCheckoutIntent
from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.renewal import checkout_integration_identity
from apps.billing.views import PaystackReferenceNotFound, _reconcile_verified_payment
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ControlToken,
    ProjectSubscription,
    UserMFA,
)
from apps.controlplane.passwordless import verified_user
from apps.ingress import models as testing_models
from apps.security.mfa import _encrypt
from apps.security.models import WorkspaceSAMLBinding
from apps.security.saml_login import _issue_scoped_token
from tests import test_saml_workspace_login as saml_fixture
from tests.project_fixtures import create_test_project

API_PROVIDER = "apps.billing.payment_intents_api._paystack"
VERIFY_PROVIDER = "apps.billing.views._paystack"
CATALOG = {
    "team": {
        "amount_minor": 1200,
        "currency": "GHS",
        "monthly_event_quota": 10_000,
        "billing_kind": "period",
    },
    "flex": {
        "amount_minor": 800,
        "currency": "GHS",
        "credits_per_purchase": 500,
        "billing_kind": "credits",
    },
}
PAYSTACK_SECRET = "sk_test_fixture_never_used"
CONFIG = override_settings(
    HOOKSTRIDE_FRONTEND_ORIGIN="https://dashboard.example.invalid",
    HOOKSTRIDE_DIRECT_PLANS=CATALOG,
    HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=False,
    PAYSTACK_SECRET_KEY=PAYSTACK_SECRET,
    PAYSTACK_WEBHOOK_SECRET="",
)


def create_fixture():
    user = verified_user(email="intent-owner@example.invalid", workspace_name="Checkout fixture")
    return user, create_test_project(user)


def client_for(user):
    UserMFA.objects.get_or_create(
        user=user,
        defaults={
            "confirmed_at": timezone.now(),
            "encrypted_secret": _encrypt("ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"),
        },
    )
    token, raw = _issue_control_token(user, mfa_verified=True)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    client.control_token = token
    return client


def url_for(project, intent_id=None):
    url = f"/control/v2/projects/{project.pk}/billing/payment-intents/"
    return url if intent_id is None else f"{url}{intent_id}/"


def initialize(_path, *, payload):
    return {
        "reference": payload["reference"],
        "authorization_url": "https://checkout.paystack.com/test-session",
    }


FLEX = {
    "plan_code": "flex",
    "expected_amount_minor": 1600,
    "currency": "GHS",
    "expected_flex_credits": 1000,
    "flex_bundles": 2,
}
TEAM = {
    "plan_code": "team",
    "expected_amount_minor": 1200,
    "expected_team_events": 10_000,
    "currency": "GHS",
}


@CONFIG
class BillingPaymentIntentTests(TestCase):
    def setUp(self):
        patcher = patch.dict("os.environ", {"BILLING_PLANS_JSON": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.owner, self.project = create_fixture()
        self.client = client_for(self.owner)

    def post(self, data=None, key="stable-request"):
        return self.client.post(
            url_for(self.project),
            FLEX if data is None else data,
            format="json",
            secure=True,
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @patch(API_PROVIDER, side_effect=initialize)
    def test_current_terms_receive_one_provider_reference_and_no_unverified_credit(self, provider):
        first = self.post()
        self.assertEqual(first.status_code, 201, first.data)
        data = first.json()
        self.assertEqual(data["status"], "requires_payment")
        self.assertIn("no-store", first.headers["Cache-Control"])
        with patch.dict(
            "os.environ",
            {
                "BILLING_PLANS_JSON": json.dumps(
                    {
                        **CATALOG,
                        "flex": {**CATALOG["flex"], "amount_minor": 1000},
                    }
                )
            },
        ):
            repeat = self.post()
        self.assertEqual(repeat.status_code, 200, repeat.data)
        self.assertEqual(data, repeat.json())
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(provider.call_args.kwargs["payload"]["amount"], "1600")
        self.assertRegex(data["reference"], r"^whr-intent-[0-9a-f]{32}$")
        charge = BillingRecord.objects.get()
        self.assertEqual(charge.status, BillingRecord.Status.UNVERIFIED)
        self.assertIsNone(charge.credits_granted)
        self.assertEqual(charge.reserved_plan["credits_per_purchase"], 1000)
        self.assertFalse(self.project.subscription.metadata.get("flex_credits"))
        self.assertEqual(BillingCheckoutIntent.objects.count(), 1)
        detail = self.client.get(url_for(self.project, data["id"]), secure=True)
        self.assertEqual(detail.json(), data)

    @patch(API_PROVIDER, side_effect=initialize)
    def test_quote_and_request_identity_are_not_overwritten(self, provider):
        invalid = self.post({**FLEX, "expected_flex_credits": 101})
        self.assertEqual(invalid.status_code, 409)
        self.assertEqual(self.post({**FLEX, "auto_renew": True}).status_code, 400)
        self.assertEqual(self.post(key="").status_code, 400)
        self.assertEqual(self.post(key="bad,key").status_code, 400)
        legacy = self.client.post(
            url_for(self.project).replace("/control/v2/", "/control/v1/"),
            FLEX,
            format="json",
            secure=True,
            HTTP_IDEMPOTENCY_KEY="legacy-v1",
        )
        self.assertEqual(legacy.status_code, 404)
        self.assertFalse(BillingRecord.objects.exists())
        self.assertEqual(self.post({**TEAM, "expected_team_events": 100}).status_code, 409)
        accepted = self.post()
        self.assertEqual(accepted.status_code, 201)
        legacy_checkout = self.client.post(
            reverse("control-billing-flex-checkout", args=[self.project.pk]),
            {
                "plan_code": "flex",
                "flex_bundles": 1,
                "expected_plan_amount_minor": 800,
                "expected_plan_currency": "GHS",
                "expected_flex_credits": 500,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(legacy_checkout.status_code, 400)
        self.assertIn("Resolve the existing", str(legacy_checkout.json()))
        self.assertEqual(self.post(TEAM).json()["code"], "IDEMPOTENCY_KEY_CONFLICT")
        blocked = self.post(key="different-key")
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["code"], "PAYMENT_AWAITING_VERIFICATION")
        self.assertEqual(BillingRecord.objects.count(), 1)
        provider.assert_called_once()

    @patch(API_PROVIDER, side_effect=ValueError)
    def test_unknown_initialization_can_only_be_reconciled_not_reissued(self, provider):
        unknown = self.post()
        self.assertEqual(unknown.status_code, 202, unknown.data)
        self.assertEqual(unknown.json()["status"], "unconfirmed")
        self.assertIsNone(unknown.json()["authorization_url"])
        self.assertEqual(self.post().json(), unknown.json())
        self.assertEqual(self.post(key="another").status_code, 409)
        self.assertEqual(
            BillingRecord.objects.get().unissued_checkout_identity, checkout_integration_identity()
        )
        provider.assert_called_once()
        BillingRecord.objects.update(created_at=timezone.now() - timedelta(hours=2))
        with patch(VERIFY_PROVIDER, side_effect=PaystackReferenceNotFound("Explicit absence")):
            self.assertEqual(_reconcile_verified_payment(unknown.json()["reference"]), "unverified")
        self.assertEqual(self.post().json()["status"], "expired")
        # A fresh explicitly confirmed purchase can proceed after proved absence.
        self.assertEqual(self.post(key="another").status_code, 202)
        self.assertEqual(provider.call_count, 2)

    @patch(
        API_PROVIDER,
        return_value={
            "authorization_url": "https://checkout.paystack.com/not-ours",
            "reference": "not-ours",
        },
    )
    def test_unrelated_provider_link_is_not_disclosed(self, provider):
        result = self.post()
        self.assertEqual(result.status_code, 202, result.data)
        self.assertIsNone(result.json()["authorization_url"])
        self.assertEqual(BillingCheckoutIntent.objects.get().authorization_url, "")
        provider.assert_called_once()

    @patch(API_PROVIDER, side_effect=initialize)
    def test_project_owner_actor_and_testing_scope(self, provider):
        accepted = self.post().json()
        anonymous = APIClient()
        self.assertEqual(
            anonymous.get(url_for(self.project, accepted["id"]), secure=True).status_code, 401
        )
        member = get_user_model().objects.create_user(
            username="member@example.invalid",
            email="member@example.invalid",
        )
        AccountMembership.objects.create(
            account=self.project.account,
            user=member,
            role=AccountMembership.Role.VIEWER,
        )
        self.assertEqual(
            client_for(member).get(url_for(self.project, accepted["id"]), secure=True).status_code,
            404,
        )
        foreign = verified_user(email="foreign@example.invalid", workspace_name="Other fixture")
        foreign_project = create_test_project(foreign)
        self.assertEqual(
            client_for(foreign)
            .get(url_for(foreign_project, accepted["id"]), secure=True)
            .status_code,
            404,
        )
        testing = testing_models.TestingWorkspaceProject.objects.create(
            account=self.project.account,
            name="Simulation",
        )
        self.assertEqual(
            self.client.post(
                url_for(testing),
                FLEX,
                format="json",
                secure=True,
                HTTP_IDEMPOTENCY_KEY="no-testing",
            ).status_code,
            404,
        )
        AccountMembership.objects.filter(account=self.project.account, user=self.owner).update(
            is_active=False,
        )
        self.assertEqual(
            self.client.get(url_for(self.project, accepted["id"]), secure=True).status_code,
            404,
        )
        provider.assert_called_once()

    def test_owner_removed_during_provider_io_does_not_see_checkout_link(self):
        def remove_owner(path, *, payload):
            AccountMembership.objects.filter(account=self.project.account, user=self.owner).update(
                is_active=False,
            )
            return initialize(path, payload=payload)

        with patch(API_PROVIDER, side_effect=remove_owner) as provider:
            response = self.post()
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("authorization_url", response.json())
        self.assertEqual(BillingRecord.objects.count(), 1)
        provider.assert_called_once()

    @patch(API_PROVIDER, side_effect=initialize)
    def test_verified_signed_webhook_only_settles_exact_amount_once(self, provider):
        accepted = self.post().json()
        reference = accepted["reference"]
        raw = json.dumps({"event": "charge.success", "data": {"reference": reference}})
        signature = hmac.new(PAYSTACK_SECRET.encode(), raw.encode(), hashlib.sha512).hexdigest()
        url = reverse("billing-paystack-webhook")
        verified = {"reference": reference, "status": "success", "amount": 1600, "currency": "GHS"}
        with patch(VERIFY_PROVIDER, return_value={**verified, "amount": 1599}):
            invalid = self.client.post(
                url,
                raw,
                content_type="application/json",
                HTTP_X_PAYSTACK_SIGNATURE=signature,
                secure=True,
            )
        self.assertEqual(invalid.status_code, 400)
        self.assertIsNone(BillingRecord.objects.get().credits_granted)
        with patch(VERIFY_PROVIDER, return_value=verified) as verify:
            for _ in range(2):
                reply = self.client.post(
                    url,
                    raw,
                    content_type="application/json",
                    HTTP_X_PAYSTACK_SIGNATURE=signature,
                    secure=True,
                )
                self.assertEqual(reply.status_code, 200)
            verify.assert_called_once()
        charge = BillingRecord.objects.get()
        self.assertEqual(charge.credits_granted, 1000)
        self.assertEqual(charge.subscription.metadata["flex_credits"], 1000)
        receipt = self.client.get(url_for(self.project, accepted["id"]), secure=True).json()
        self.assertEqual(receipt["status"], "succeeded")
        self.assertIsNone(receipt["authorization_url"])
        provider.assert_called_once()

    @patch(API_PROVIDER, side_effect=initialize)
    def test_unrelated_integration_cannot_settle_an_existing_intent(self, provider):
        accepted = self.post().json()
        reference = accepted["reference"]
        verified = {"reference": reference, "status": "success", "amount": 1600, "currency": "GHS"}
        with (
            override_settings(PAYSTACK_SECRET_KEY="sk_test_different_fixture_never_used"),
            patch(VERIFY_PROVIDER, return_value=verified) as verify,
        ):
            self.assertEqual(_reconcile_verified_payment(reference), "conflict")
            verify.assert_not_called()
        charge = BillingRecord.objects.get()
        self.assertEqual(charge.status, BillingRecord.Status.UNVERIFIED)
        self.assertIsNone(charge.credits_granted)
        with patch(VERIFY_PROVIDER, return_value=verified):
            self.assertEqual(_reconcile_verified_payment(reference), "succeeded")
        self.assertEqual(BillingRecord.objects.get().credits_granted, 1000)

    @patch(API_PROVIDER, side_effect=initialize)
    def test_unrelated_integration_cannot_reverse_an_existing_intent(self, provider):
        accepted = self.post().json()
        reference = accepted["reference"]
        verified = {
            "reference": reference, "status": "success",
            "amount": 1600, "currency": "GHS", "id": 123,
        }
        with patch(VERIFY_PROVIDER, return_value=verified):
            self.assertEqual(_reconcile_verified_payment(reference), "succeeded")
        refund = {
            "id": 321, "transaction": 123, "amount": 1600,
            "currency": "GHS", "status": "processed", "reference": "refund-fixture",
        }
        kwargs = {
            "reference": reference, "refund_reference": "refund-fixture",
            "amount_minor": 1600, "currency": "GHS",
        }
        with (
            override_settings(PAYSTACK_SECRET_KEY="sk_test_different_fixture_never_used"),
            patch(VERIFY_PROVIDER, return_value=verified) as verify,
        ):
            self.assertEqual(reconcile_paystack_refund(**kwargs), "mismatch")
            verify.assert_not_called()
        self.assertFalse(BillingRefund.objects.exists())
        self.assertEqual(BillingRecord.objects.get().status, BillingRecord.Status.SUCCEEDED)
        with patch(VERIFY_PROVIDER, side_effect=[verified, [refund]]):
            self.assertEqual(reconcile_paystack_refund(**kwargs), "processed")
        self.assertEqual(BillingRefund.objects.count(), 1)
        self.assertEqual(BillingRecord.objects.get().status, BillingRecord.Status.REFUNDED)


    def test_revoked_or_expired_session_during_provider_io_never_sees_payment_link(self):
        for revoked in (True, False):
            if not revoked:
                # Distinct fresh fixture scope for the second provider initialization.
                self.owner = verified_user(
                    email="expiry-owner@example.invalid", workspace_name="Expiry fixture"
                )
                self.project = create_test_project(self.owner)
                self.client = client_for(self.owner)
            token_id = self.client.control_token.pk

            def invalidate(path, *, payload, revoked=revoked, token_id=token_id):
                changes = (
                    {"is_active": False, "revoked_at": timezone.now()} if revoked
                    else {"expires_at": timezone.now() - timedelta(seconds=1)}
                )
                ControlToken.objects.filter(pk=token_id).update(**changes)
                return initialize(path, payload=payload)

            with patch(API_PROVIDER, side_effect=invalidate) as provider:
                response = self.post()
                self.assertEqual(response.status_code, 401, response.data)
                self.assertNotIn("authorization_url", response.json())
                provider.assert_called_once()
                intent = BillingCheckoutIntent.objects.get(
                    subscription_id=self.project.subscription.pk
                )
                stale = self.client.get(url_for(self.project, intent.pk), secure=True)
                self.assertEqual(stale.status_code, 401)
                # A fresh authorized session can resume exactly the original purchase;
                # the stale one did not receive a link or produce a new reservation.
                self.client = client_for(self.owner)
                detail = self.client.get(url_for(self.project, intent.pk), secure=True)
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(detail.json()["status"], "requires_payment")
                self.assertEqual(self.post().json()["id"], str(intent.pk))
                provider.assert_called_once()

    def test_unknown_provider_outcome_still_requires_current_session_for_receipt(self):
        token_id = self.client.control_token.pk

        def revoke_and_fail(_path, *, payload):
            ControlToken.objects.filter(pk=token_id).update(
                revoked_at=timezone.now(), is_active=False
            )
            raise ValueError("Unconfirmed synthetic provider response.")

        with patch(API_PROVIDER, side_effect=revoke_and_fail) as provider:
            response = self.post()
            self.assertEqual(response.status_code, 401, response.data)
            self.assertNotIn("authorization_url", response.json())
            provider.assert_called_once()
        intent = BillingCheckoutIntent.objects.get()
        self.assertEqual(intent.state, BillingCheckoutIntent.State.UNCONFIRMED)
        self.client = client_for(self.owner)
        receipt = self.client.get(url_for(self.project, intent.pk), secure=True)
        self.assertEqual(receipt.status_code, 200)
        self.assertIsNone(receipt.json()["authorization_url"])

    @patch(API_PROVIDER, side_effect=initialize)
    def test_idempotent_and_detail_reads_recheck_persisted_session_under_lock(self, provider):
        accepted = self.post().json()
        token_id = self.client.control_token.pk

        def revoke_after_workspace_lock(account_id, **kwargs):
            lock_workspace(account_id, **kwargs)
            ControlToken.objects.filter(pk=token_id).update(
                revoked_at=timezone.now(), is_active=False
            )

        with patch(
            "apps.billing.session_authority.lock_workspace", side_effect=revoke_after_workspace_lock
        ):
            for response in (
                self.post(),
                self.client.get(url_for(self.project, accepted["id"]), secure=True),
            ):
                self.assertEqual(response.status_code, 401, response.data)
                self.assertNotIn("authorization_url", response.json())
        self.assertEqual(BillingRecord.objects.count(), 1)
        provider.assert_called_once()


@CONFIG
class BillingPaymentIntentPostgresTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Real PostgreSQL required for concurrent payment mutex proof.")
        patcher = patch.dict("os.environ", {"BILLING_PLANS_JSON": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.owner, self.project = create_fixture()

    def _post(self, key):
        try:
            response = client_for(self.owner).post(
                url_for(self.project),
                FLEX,
                format="json",
                secure=True,
                HTTP_IDEMPOTENCY_KEY=key,
            )
            return response.status_code, response.json()
        finally:
            connections.close_all()

    def test_same_key_parallel_initialization_and_parallel_settlement_are_exact_once(self):
        entered, finish = Event(), Event()

        def slow_provider(path, *, payload):
            entered.set()
            if not finish.wait(5):
                raise RuntimeError("Fixture did not release provider")
            return initialize(path, payload=payload)

        with (
            ThreadPoolExecutor(max_workers=2) as runner,
            patch(API_PROVIDER, side_effect=slow_provider) as init,
        ):
            first = runner.submit(self._post, "parallel")
            self.assertTrue(entered.wait(5))
            try:
                duplicate_status, duplicate = runner.submit(self._post, "parallel").result(5)
                foreign_status, foreign = runner.submit(self._post, str(uuid4())).result(5)
                self.assertEqual(duplicate_status, 200)
                self.assertEqual(duplicate["status"], "initializing")
                self.assertIsNone(duplicate["authorization_url"])
                self.assertEqual(foreign_status, 409)
                self.assertEqual(foreign["code"], "PAYMENT_AWAITING_VERIFICATION")
                self.assertEqual(BillingRecord.objects.count(), 1)
                init.assert_called_once()
            finally:
                finish.set()
            status, accepted = first.result(5)
        self.assertEqual(status, 201)
        self.assertEqual(duplicate["id"], accepted["id"])
        self.assertEqual(duplicate["reference"], accepted["reference"])

        gate = Barrier(2)
        reference = accepted["reference"]

        def verified(_path):
            gate.wait(5)
            return {"reference": reference, "status": "success", "amount": 1600, "currency": "GHS"}

        def reconcile():
            try:
                return _reconcile_verified_payment(reference)
            finally:
                connections.close_all()

        with (
            ThreadPoolExecutor(max_workers=2) as runner,
            patch(VERIFY_PROVIDER, side_effect=verified),
        ):
            futures = [runner.submit(reconcile), runner.submit(reconcile)]
            self.assertCountEqual([f.result(5) for f in futures], ["succeeded", "already"])
        charge = BillingRecord.objects.get()
        self.assertEqual(charge.credits_granted, 1000)
        self.assertEqual(charge.subscription.metadata["flex_credits"], 1000)


    def test_workspace_lock_wait_revoked_or_expired_before_reservation_does_not_initialize(self):
        for revoked in (True, False):
            client = client_for(self.owner)
            reached = Event()

            def wait_workspace(account_id, *, reached=reached, **kwargs):
                reached.set()
                return lock_workspace(account_id, **kwargs)

            def reserve(client=client):
                try:
                    response = client.post(
                        url_for(self.project), FLEX, format="json", secure=True,
                        HTTP_IDEMPOTENCY_KEY="blocked",
                    )
                    return response.status_code, response.data
                finally:
                    connections.close_all()

            with (
                patch("apps.billing.session_authority.lock_workspace", side_effect=wait_workspace),
                patch(API_PROVIDER, side_effect=AssertionError) as provider,
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                with transaction.atomic():
                    lock_workspace(self.project.account_id)
                    result = pool.submit(reserve)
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
            self.assertFalse(BillingCheckoutIntent.objects.exists())
            self.assertFalse(BillingRecord.objects.exists())


configured = saml_fixture.configured


@pytest.mark.django_db
def test_saml_session_scope_and_revoked_binding_are_rechecked_at_reservation(configured):
    _, _, project, other, owner, *_ = configured
    binding = WorkspaceSAMLBinding.objects.get(membership=owner)
    raw = _issue_scoped_token(binding, None)["token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")

    def invalidate_after_workspace_lock(account_id, **kwargs):
        lock_workspace(account_id, **kwargs)
        WorkspaceSAMLBinding.objects.filter(pk=binding.pk).update(
            invalidated_at=timezone.now()
        )

    ProjectSubscription.objects.get_or_create(
        project=project,
        defaults={"provider": ProjectSubscription.Provider.DIRECT, "plan_code": "free"},
    )
    with (
        CONFIG,
        patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}),
        patch(API_PROVIDER, side_effect=AssertionError) as provider,
    ):
        wrong = client.post(
            url_for(other), FLEX, format="json", secure=True,
            HTTP_IDEMPOTENCY_KEY="other",
        )
        assert wrong.status_code == 403, wrong.data
        valid_scope = client.post(
            url_for(project), {**FLEX, "expected_amount_minor": 999},
            format="json", secure=True, HTTP_IDEMPOTENCY_KEY="stale-offer",
        )
        assert valid_scope.status_code == 409, valid_scope.data
        with patch(
            "apps.billing.session_authority.lock_workspace",
            side_effect=invalidate_after_workspace_lock,
        ):
            response = client.post(
                url_for(project), FLEX, format="json", secure=True,
                HTTP_IDEMPOTENCY_KEY="saml-revoked",
            )
        assert response.status_code == 401, response.data
        provider.assert_not_called()
        assert not BillingRecord.objects.exists()
