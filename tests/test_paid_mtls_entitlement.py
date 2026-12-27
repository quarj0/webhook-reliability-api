"""Paid mTLS uses canonical workspace subscriptions, not feature grants."""

import base64
import json
import os
from datetime import timedelta

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.models import WorkspaceEnterpriseContract
from apps.billing.paid_security import paid_security_subscription
from apps.controlplane.models import ProjectSubscription
from apps.destinations.inbound_mtls_projection import read_inbound_mtls_projection
from apps.destinations.models import EndpointMTLSCredential, InboundMTLSCredential
from apps.destinations.mtls_credentials import decrypt_client_identity
from apps.destinations.mtls_entitlement import mtls_contract
from apps.destinations.mtls_projection import seal_mtls_projection
from apps.webhooks.models import Project
from tests import test_destination_mtls_preparation as outbound_fixture
from tests import test_inbound_mtls_credential_api as inbound_fixture
from tests.enterprise_fixtures import enterprise_contract
from tests.test_destination_mtls_preparation import identity


def subscription(project, plan="flex", **kwargs):
    return ProjectSubscription.objects.create(
        project=project,
        plan_code=plan,
        **{
            "provider": ProjectSubscription.Provider.DIRECT,
            "metadata": {"flex_credits": 25000},
            "current_period_end": (timezone.now() + timedelta(hours=1) if plan == "team" else None),
            **kwargs,
        },
    )


# These are fixture-bearing TestCase subclasses, so they also prove existing
# Enterprise behavior is unchanged. New cases exercise the actual HTTPS API.


@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"m" * 32).decode())
class PaidOutboundMTLSTests(TestCase):
    setUp = outbound_fixture.DestinationMTLSPreparationTests.setUp
    authenticate = outbound_fixture.DestinationMTLSPreparationTests.authenticate
    url = outbound_fixture.DestinationMTLSPreparationTests.url

    def test_paid_workspace_plan_can_prepare_same_workspace_other_project(self):
        for plan in ("flex", "team"):
            with self.subTest(plan=plan):
                ProjectSubscription.objects.all().delete()
                sub = subscription(self.sibling, plan)
                material = identity()
                result = self.client.put(self.url(), material, format="json", secure=True)
                self.assertEqual(result.status_code, 200, result.data)
                self.assertTrue(result.data["entitled"])
                self.assertFalse(result.data["activation_available"])
                row = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
                current = paid_security_subscription(self.account.pk, ("flex", "team"))
                self.assertEqual(row.paid_subscription_id, sub.pk)
                self.assertEqual(row.paid_security_epoch, current.security_entitlement_epoch)
                self.assertIsNone(row.enterprise_contract_id)
                self.assertEqual(decrypt_client_identity(self.endpoint, row), material)
                self.assertNotIn(b"PRIVATE KEY", result.content)
                self.assertFalse(WorkspaceEnterpriseContract.objects.exists())
                self.assertEqual(self.client.get(self.url(), secure=True).data["state"], "prepared")

    def test_nonpaid_or_foreign_authority_cannot_prepare(self):
        sample = identity()
        subscription(self.other_project, "team")
        self.assertEqual(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, 403
        )
        for plan, fields in (
            ("free", {}),
            ("team", {"current_period_end": timezone.now() - timedelta(seconds=1)}),
            ("team", {"current_period_end": None}),
            ("flex", {"status": ProjectSubscription.Status.CANCELLED}),
            ("team", {"provider": ProjectSubscription.Provider.RAPIDAPI}),
        ):
            with self.subTest(plan=plan, fields=fields):
                ProjectSubscription.objects.filter(project=self.sibling).delete()
                subscription(self.sibling, plan, **fields)
                self.assertEqual(
                    self.client.put(self.url(), sample, format="json", secure=True).status_code,
                    403,
                )
        ProjectSubscription.objects.filter(project=self.sibling).delete()
        subscription(self.sibling)
        Project.objects.filter(pk=self.project.pk).update(is_active=False)
        self.assertEqual(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, 404
        )
        # Even a cached active target cannot be projected after archive.
        self.assertIsNone(mtls_contract(self.project))
        # Production-only storage fence remains intact; a wrong-mode projection
        # is rejected before any credential or paid-plan authority is read.
        self.project.environment = Project.Environment.TESTING
        self.assertIsNone(mtls_contract(self.project))

    def test_archived_paying_project_preserves_outbound_workspace_entitlement(self):
        sub = subscription(self.sibling)
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        credential = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        Project.objects.filter(pk=self.sibling.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url(), secure=True).data["state"], "prepared")
        self.assertEqual(
            mtls_contract(self.project, credential=credential).epoch, credential.paid_security_epoch
        )
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        credential.refresh_from_db()
        self.assertEqual(credential.paid_subscription_id, sub.pk)
        self.assertEqual(
            self.client.put(
                self.url(self.sibling, self.sibling_endpoint),
                identity(),
                format="json",
                secure=True,
            ).status_code,
            404,
        )

    def test_paid_credentials_do_not_resurrect_on_refund_repurchase(self):
        if connection.vendor != "postgresql":
            pytest.skip("Requires database-enforced paid security authority epochs.")
        sub = subscription(self.sibling)
        material = identity()
        self.assertEqual(
            self.client.put(self.url(), material, format="json", secure=True).status_code, 200
        )
        row = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        row.required_at = timezone.now()
        row.save(update_fields=["required_at"])
        first = row.paid_security_epoch
        ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="free")
        result = self.client.get(self.url(), secure=True)
        self.assertFalse(result.data["entitled"])
        self.assertEqual(result.data["state"], "expired")
        self.assertTrue(result.data["required"])
        ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="flex")
        result = self.client.get(self.url(), secure=True)
        self.assertTrue(result.data["entitled"])
        self.assertEqual(result.data["state"], "expired")
        self.assertTrue(result.data["required"])
        grant = mtls_contract(self.project)
        self.assertNotEqual(grant.epoch, first)
        self.assertIsNone(mtls_contract(self.project, credential=row))
        row.paid_security_epoch = grant.epoch
        with self.assertRaises(ValueError):
            decrypt_client_identity(self.endpoint, row)
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        row.refresh_from_db()
        self.assertEqual(row.paid_security_epoch, grant.epoch)
        self.assertIsNotNone(row.required_at)

    def test_team_projection_bound_to_actual_period_and_continuous_renewal(self):
        if connection.vendor != "postgresql":
            pytest.skip("Requires database-enforced paid security authority epochs.")
        sub = subscription(
            self.sibling, "team", current_period_end=timezone.now() + timedelta(seconds=100)
        )
        material = identity()
        self.assertEqual(
            self.client.put(self.url(), material, format="json", secure=True).status_code, 200
        )
        row = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        grant = mtls_contract(self.project, credential=row)
        key = b"x" * 32
        nonce = os.urandom(12)
        aad = f"hookstride:go-destination:v1:{self.project.pk}:{self.endpoint.pk}".encode()
        inner = nonce + AESGCM(key).encrypt(
            nonce,
            json.dumps(
                {
                    "url": self.endpoint.url,
                    "secret": "fixture",
                }
            ).encode(),
            aad,
        )
        blob, _ = seal_mtls_projection(self.endpoint, row, grant, inner, key, now=timezone.now())
        projection = json.loads(
            AESGCM(key).decrypt(blob[:12], blob[12:], aad.replace(b":v1:", b":v4:"))
        )
        self.assertLessEqual(projection["expires_at"], int(sub.current_period_end.timestamp()))
        ProjectSubscription.objects.filter(pk=sub.pk).update(
            current_period_end=sub.current_period_end + timedelta(days=30)
        )
        self.assertEqual(mtls_contract(self.project, credential=row).epoch, grant.epoch)
        ProjectSubscription.objects.filter(pk=sub.pk).update(
            current_period_end=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(ValueError):
            seal_mtls_projection(self.endpoint, row, grant, inner, key, now=timezone.now())
        ProjectSubscription.objects.filter(pk=sub.pk).update(
            current_period_end=timezone.now() + timedelta(days=30)
        )
        self.assertIsNone(mtls_contract(self.project, credential=row))

    def test_foreign_paid_binding_does_not_authorize_outbound(self):
        subscription(self.sibling)
        foreign = subscription(self.other_project)
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        self.assertIn(
            self.client.put(
                self.url(self.other_project, self.other_endpoint),
                identity(),
                format="json",
                secure=True,
            ).status_code,
            (403, 404),
        )
        row = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        foreign_authority = paid_security_subscription(self.foreign.pk, ("flex", "team"))
        row.paid_subscription_id = foreign.pk
        row.paid_security_epoch = foreign_authority.security_entitlement_epoch
        row.save(update_fields=["paid_subscription", "paid_security_epoch"])
        self.assertIsNone(mtls_contract(self.project, credential=row))
        with self.assertRaises(ValueError):
            decrypt_client_identity(self.endpoint, row)
        self.assertEqual(self.client.get(self.url(), secure=True).data["state"], "expired")

    def test_enterprise_purchase_does_not_displace_current_paid_identity(self):
        subscription(self.sibling)
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        row = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        original = mtls_contract(self.project, credential=row)
        agreement = enterprise_contract(self.account)
        self.assertEqual(mtls_contract(self.project), agreement)
        self.assertEqual(mtls_contract(self.project, credential=row), original)
        self.assertEqual(self.client.get(self.url(), secure=True).data["state"], "prepared")


class PaidInboundMTLSTests(TestCase):
    setUp = inbound_fixture.InboundMTLSCredentialTests.setUp
    login = inbound_fixture.InboundMTLSCredentialTests.login
    url = inbound_fixture.InboundMTLSCredentialTests.url
    input = inbound_fixture.InboundMTLSCredentialTests.input

    def test_flex_and_team_get_inbound_token_without_enterprise(self):
        for plan in ("flex", "team"):
            with self.subTest(plan=plan):
                ProjectSubscription.objects.all().delete()
                sub = subscription(self.sibling, plan)
                result = self.client.post(self.url(), self.input(), format="json", secure=True)
                self.assertEqual(result.status_code, 201, result.data)
                self.assertFalse(result.data["runtime_available"])
                row = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
                self.assertEqual(row.paid_subscription_id, sub.pk)
                self.assertIsNone(row.enterprise_contract_id)
                self.assertFalse(WorkspaceEnterpriseContract.objects.exists())
                self.assertNotIn(
                    result.data["token"].encode(), self.client.get(self.url(), secure=True).content
                )
                projections = read_inbound_mtls_projection(self.project, now=timezone.now())
                self.assertEqual([p.generation for p in projections], [row.generation])
                self.assertEqual(read_inbound_mtls_projection(self.other, now=timezone.now()), ())
                if plan == "team":
                    self.assertLessEqual(row.expires_at, sub.current_period_end)

    def test_archived_paying_project_preserves_inbound_workspace_entitlement(self):
        sub = subscription(self.sibling, "team")
        result = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(result.status_code, 201, result.data)
        row = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
        Project.objects.filter(pk=self.sibling.pk).update(is_active=False)
        self.assertEqual(
            [p.generation for p in read_inbound_mtls_projection(self.project, now=timezone.now())],
            [row.generation],
        )
        result = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(result.status_code, 201, result.data)
        new = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
        self.assertEqual(new.paid_subscription_id, sub.pk)
        self.assertEqual(new.paid_security_epoch, row.paid_security_epoch)
        self.assertEqual(
            self.client.post(
                self.url(self.sibling), self.input(), format="json", secure=True
            ).status_code,
            404,
        )
        Project.objects.filter(pk=self.project.pk).update(is_active=False)
        self.assertEqual(read_inbound_mtls_projection(self.project, now=timezone.now()), ())

    def test_inbound_credential_not_reactivated_by_repurchase(self):
        if connection.vendor != "postgresql":
            pytest.skip("Requires database-enforced paid security authority epochs.")
        sub = subscription(self.sibling)
        result = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(result.status_code, 201, result.data)
        old = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
        ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="free")
        self.assertEqual(read_inbound_mtls_projection(self.project, now=timezone.now()), ())
        self.assertEqual(
            self.client.post(self.url(), self.input(), format="json", secure=True).status_code, 403
        )
        ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="flex")
        self.assertEqual(read_inbound_mtls_projection(self.project, now=timezone.now()), ())
        result = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(result.status_code, 201, result.data)
        new = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
        self.assertNotEqual(old.paid_security_epoch, new.paid_security_epoch)
        self.assertEqual(
            [p.generation for p in read_inbound_mtls_projection(self.project, now=timezone.now())],
            [new.generation],
        )

    def test_foreign_paid_binding_does_not_authorize_inbound(self):
        subscription(self.sibling)
        foreign = subscription(self.other)
        self.assertIn(
            self.client.post(
                self.url(self.other), self.input(), format="json", secure=True
            ).status_code,
            (403, 404),
        )
        result = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(result.status_code, 201, result.data)
        row = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
        foreign_authority = paid_security_subscription(self.other_account.pk, ("flex", "team"))
        row.paid_subscription_id = foreign.pk
        row.paid_security_epoch = foreign_authority.security_entitlement_epoch
        row.save(update_fields=["paid_subscription", "paid_security_epoch"])
        self.assertEqual(read_inbound_mtls_projection(self.project, now=timezone.now()), ())
        self.assertEqual(read_inbound_mtls_projection(self.other, now=timezone.now()), ())

    def test_active_credential_limit_spans_paid_and_custom(self):
        subscription(self.sibling)
        for _ in range(10):
            response = self.client.post(self.url(), self.input(), format="json", secure=True)
            self.assertEqual(response.status_code, 201, response.data)
        enterprise_contract(self.account)
        response = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(len(read_inbound_mtls_projection(self.project, now=timezone.now())), 10)
