"""Non-event edge lease and exact scoped readiness observation tests."""

import json
from datetime import timedelta
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.models import AccountMembership, ProjectSubscription, UserMFA
from apps.destinations import inbound_mtls_readiness as readiness
from apps.destinations.inbound_mtls_issuer import _b64
from apps.destinations.models import InboundMTLSCredential
from apps.security.models import WorkspaceSAMLBinding, WorkspaceSAMLConfiguration
from apps.security.saml_identity import subject_digest
from apps.security.saml_login import _issue_scoped_token
from apps.webhooks.models import Account, Project
from scripts.ops.mtls_staging_edge_probe import write_attestation
from tests import test_inbound_mtls_credential_api as fixture_module
from tests.enterprise_fixtures import enterprise_contract


def test_signed_edge_lease_exact_instance_and_expiry(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    path = tmp_path / "private-key"
    path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    path.chmod(0o600)
    (tmp_path / "attestor-verifier").write_text(
        _b64(key.public_key().public_bytes_raw()), encoding="ascii",
    )
    public = tmp_path / "edge-attestation.json"
    instance = "a" * 64
    write_attestation(instance, sha256(b"disposable-origin-fixture").hexdigest(), path, public)
    monkeypatch.setattr(readiness, "EDGE_DIRECTORY", tmp_path)
    assert readiness.verified_edge_lease()["instance"] == instance
    with pytest.raises(ValueError):
        readiness.verified_edge_lease(now=timezone.now() + timedelta(minutes=3))
    lease = json.loads(public.read_bytes())
    lease["payload"] = _b64(b'{"instance":"forged"}')
    public.write_text(json.dumps(lease), encoding="ascii")
    with pytest.raises(InvalidSignature):
        readiness.verified_edge_lease()


@override_settings(SECRET_KEY="synthetic-readiness-test-only-" * 3)
class InboundMTLSReadinessTests(TestCase):
    setUp = fixture_module.InboundMTLSCredentialTests.setUp
    login = fixture_module.InboundMTLSCredentialTests.login
    url = fixture_module.InboundMTLSCredentialTests.url
    input = fixture_module.InboundMTLSCredentialTests.input

    def test_exact_private_receipt_and_late_scope_recheck(self):
        now = timezone.now()
        subscription = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
            current_period_end=now + timedelta(hours=1),
        )
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        WorkspaceGoAllocation.objects.create(
            workspace=self.account, subscription=subscription, source="team",
            target_id=uuid4(), epoch=1, month=now.date().replace(day=1),
            expires_at=now + timedelta(hours=1), units=100, project_ids=[str(self.project.pk)],
        )
        created = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(created.status_code, 201, created.data)
        row = InboundMTLSCredential.objects.get(pk=created.data["credential"]["id"])
        process_key = Ed25519PrivateKey.generate()
        lease = {
            "instance": process_key.public_key().public_bytes_raw().hex(),
            "expires_at": int(now.timestamp()) + 120,
        }
        replies = []
        seen = []

        async def exchange(body, signature):
            command = json.loads(body)
            self.assertEqual(command["workspace"], str(self.account.pk))
            self.assertEqual(command["project"], str(self.project.pk))
            self.assertEqual(command["credentials"][0]["generation"], str(row.generation))
            seen.append(command)
            response = {
                "instance": lease["instance"], "project": str(self.project.pk),
                "workspace": str(self.account.pk), "ready": True,
                "target": command["target"], "expires_at": command["expires_at"],
                "credentials": [{"generation": str(row.generation), "projected": True}],
            }
            raw = readiness._canonical(response)
            proof = _b64(process_key.sign(readiness.RECEIPT_DOMAIN + sha256(body).digest() + raw))
            replies.append((raw, proof))
            return raw, proof

        route = self.url() + "readiness/"
        with (
            patch(
                "apps.destinations.inbound_mtls_readiness.verified_edge_lease", return_value=lease,
            ),
            patch("apps.destinations.inbound_mtls_readiness._exchange", side_effect=exchange),
        ):
            result = self.client.get(route, secure=True)
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data, {
                "edge_attested": True, "project_projected": True,
                "funded_delivery_verified": False,
                "credentials": [{"id": str(row.pk), "projected": True}],
            })
            self.assertNotIn(row.external_digest.encode(), result.content)
            self.assertNotIn(row.internal_digest.encode(), result.content)
            self.assertEqual(
                self.client.get(self.url(self.other) + "readiness/", secure=True).status_code, 404
            )
            self.assertEqual(len(seen), 1)

            async def wrong_instance(body, signature):
                raw, _ = await exchange(body, signature)
                result = json.loads(raw)
                result["instance"] = "b" * 64
                forged = readiness._canonical(result)
                proof = _b64(process_key.sign(
                    readiness.RECEIPT_DOMAIN + sha256(body).digest() + forged
                ))
                return forged, proof

            async def wrong_key(body, signature):
                raw, _ = await exchange(body, signature)
                proof = _b64(Ed25519PrivateKey.generate().sign(
                    readiness.RECEIPT_DOMAIN + sha256(body).digest() + raw
                ))
                return raw, proof

            async def tampered(body, signature):
                raw, proof = await exchange(body, signature)
                return raw + b" ", proof

            async def replay(body, signature):
                return replies[0]

            for fake in (wrong_instance, wrong_key, tampered, replay):
                with patch(
                    "apps.destinations.inbound_mtls_readiness._exchange", side_effect=fake,
                ):
                    result = self.client.get(route, secure=True)
                    self.assertEqual(result.data, readiness.unavailable())

        def revoked(project):
            projection = readiness.readiness_scope(project)
            AccountMembership.objects.filter(account=self.account, user=self.admin).update(
                role=AccountMembership.Role.DEVELOPER,
            )
            return {"edge_attested": True, "project_projected": True}, projection

        with patch("apps.destinations.inbound_mtls_api.read_mtls_readiness", side_effect=revoked):
            result = self.client.get(route, secure=True)
            self.assertIn(result.status_code, (401, 403, 404))
            self.assertNotIn("project_projected", str(result.data))


    def test_real_workspace_saml_scope_and_revoked_binding_after_read(self):
        now = timezone.now()
        member = AccountMembership.objects.get(account=self.account, user=self.admin)
        self.assertTrue(
            UserMFA.objects.filter(user=self.admin, confirmed_at__isnull=False).exists()
        )
        config = WorkspaceSAMLConfiguration.objects.create(
            account=self.account, enterprise_contract=enterprise_contract(self.account, now=now),
            certificate_expires_at=now + timedelta(days=1),
        )
        binding = WorkspaceSAMLBinding.objects.create(
            membership=member, configuration=config, subject_digest=subject_digest("fixture"),
            configuration_revision=config.revision, trust_updated_at=config.updated_at,
            membership_updated_at=member.updated_at,
        )
        foreign_account = Account.objects.create(
            name="Another workspace", slug="other-saml-readiness",
        )
        foreign = Project.objects.create(account=foreign_account, name="Other", slug="other")
        AccountMembership.objects.create(
            account=foreign_account, user=self.admin, role=AccountMembership.Role.ADMIN,
        )
        raw = _issue_scoped_token(binding, None)["token"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        route = self.url() + "readiness/"
        result = self.client.get(route, secure=True)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data, readiness.unavailable())
        self.assertEqual(
            self.client.get(self.url(foreign) + "readiness/", secure=True).status_code, 403,
        )

        def revoke_after_read(project):
            WorkspaceSAMLBinding.objects.filter(pk=binding.pk).delete()
            return readiness.unavailable(), None

        with patch(
            "apps.destinations.inbound_mtls_api.read_mtls_readiness", side_effect=revoke_after_read,
        ):
            result = self.client.get(route, secure=True)
        self.assertIn(result.status_code, (401, 403))
        self.assertNotIn("project_projected", str(result.data))
