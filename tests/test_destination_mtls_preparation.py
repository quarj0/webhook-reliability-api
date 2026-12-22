"""Disposable control-plane tests for dormant outbound mTLS preparation."""

import base64
import json
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.destinations.models import EndpointMTLSCredential, ProjectMTLSEntitlement
from apps.destinations.mtls_credentials import decrypt_client_identity
from apps.destinations.mtls_projection import seal_mtls_projection
from apps.webhooks.models import Account, APIKey, Endpoint, Project
from tests.enterprise_fixtures import enterprise_contract


def identity(*, expired=False, client=True):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-client")])
    now = timezone.now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=2))
        .not_valid_after(now - timedelta(hours=1) if expired else now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage(
                [
                    ExtendedKeyUsageOID.CLIENT_AUTH if client else ExtendedKeyUsageOID.SERVER_AUTH,
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return {
        "certificate_pem": cert.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        "private_key_pem": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii"),
    }


@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"m" * 32).decode())
class DestinationMTLSPreparationTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.admin = users.objects.create_user(username="mtls-admin")
        self.developer = users.objects.create_user(username="mtls-dev")
        self.account = Account.objects.create(name="Workspace A", slug="mtls-a")
        self.foreign = Account.objects.create(name="Workspace B", slug="mtls-b")
        self.project = Project.objects.create(account=self.account, name="A", slug="a")
        self.sibling = Project.objects.create(account=self.account, name="Sibling", slug="sibling")
        self.other_project = Project.objects.create(account=self.foreign, name="B", slug="b")
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="receiver",
            url="https://receiver.example.com/webhook",
        )
        self.other_endpoint = Endpoint.objects.create(
            project=self.other_project,
            name="other",
            url="https://receiver.example.com/webhook",
        )
        self.sibling_endpoint = Endpoint.objects.create(
            project=self.sibling,
            name="sibling",
            url="https://receiver.example.com/webhook",
        )
        AccountMembership.objects.create(
            account=self.account,
            user=self.admin,
            role=AccountMembership.Role.ADMIN,
        )
        AccountMembership.objects.create(
            account=self.account,
            user=self.developer,
            role=AccountMembership.Role.DEVELOPER,
        )
        UserMFA.objects.create(
            user=self.admin,
            encrypted_secret="fixture",
            confirmed_at=timezone.now(),
        )
        self.client = APIClient()
        self.authenticate(self.admin)

    def authenticate(self, user, *, mfa=True):
        token, raw = ControlToken.issue(
            user=user,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=mfa,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        return token

    def url(self, project=None, endpoint=None):
        project = project or self.project
        endpoint = endpoint or self.endpoint
        return f"/control/v2/projects/{project.pk}/destinations/{endpoint.pk}/mtls/"

    def grant(self):
        return enterprise_contract(self.account)

    def test_delivery_readback_requires_current_contract_handoff_and_generation(self):
        contract = self.grant()
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        result = self.client.put(self.url(), identity(), format="json", secure=True)
        self.assertEqual(result.status_code, 200)
        now = timezone.now()
        credential = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        credential.required_at = now
        credential.projection_verified_generation = credential.generation
        credential.projection_verified_until = now + timedelta(minutes=1)
        credential.save(update_fields=[
            "required_at", "projection_verified_generation", "projection_verified_until",
        ])
        runtime = ProjectMTLSEntitlement.objects.create(
            project=self.project, account=self.account, environment=self.project.environment,
            expires_at=contract.valid_until,
            outbound_verified_until=now + timedelta(minutes=2),
            inbound_verified_until=now + timedelta(minutes=2),
            verified_contract_id=contract.pk,
            verified_handoff_epoch=self.project.django_admission_epoch,
        )

        def status():
            response = self.client.get(self.url(), secure=True)
            self.assertEqual(response.status_code, 200)
            return response.data

        def inbound_status():
            response = self.client.get(
                f"/control/v2/projects/{self.project.pk}/mtls/inbound/", secure=True,
            )
            self.assertEqual(response.status_code, 200)
            return response.data

        self.assertTrue(status()["delivery_authentication_enforced"])
        # Bound authority is not a proof of external DNS, TCP passthrough or TLS.
        self.assertTrue(inbound_status()["binding_publication_available"])
        self.assertFalse(inbound_status()["runtime_available"])
        runtime.listener_hostname = "mtls-dev.example.com"
        runtime.listener_verified_until = now + timedelta(seconds=30)
        runtime.save(update_fields=["listener_hostname", "listener_verified_until"])
        self.assertTrue(inbound_status()["runtime_available"])
        self.assertEqual(inbound_status()["listener_hostname"], "mtls-dev.example.com")
        runtime.listener_verified_until = now - timedelta(seconds=1)
        runtime.save(update_fields=["listener_verified_until"])
        self.assertFalse(inbound_status()["runtime_available"])
        runtime.verified_handoff_epoch = uuid4()
        runtime.save(update_fields=["verified_handoff_epoch"])
        self.assertFalse(status()["activation_available"])
        self.assertFalse(status()["delivery_authentication_enforced"])
        self.assertFalse(inbound_status()["binding_publication_available"])
        runtime.verified_handoff_epoch = self.project.django_admission_epoch
        runtime.verified_contract_id = uuid4()
        runtime.save(update_fields=["verified_handoff_epoch", "verified_contract_id"])
        self.assertFalse(status()["activation_available"])
        runtime.verified_contract_id = contract.pk
        runtime.save(update_fields=["verified_contract_id"])
        credential.projection_verified_generation = uuid4()
        credential.save(update_fields=["projection_verified_generation"])
        self.assertFalse(status()["delivery_authentication_enforced"])
        self.assertTrue(status()["activation_available"])
        credential.projection_verified_generation = credential.generation
        credential.projection_verified_until = now - timedelta(seconds=1)
        credential.save(update_fields=[
            "projection_verified_generation", "projection_verified_until",
        ])
        self.assertFalse(status()["delivery_authentication_enforced"])

    def test_self_service_request_requires_verified_scope_and_paused_destination(self):
        contract = self.grant()
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(self.url(), {}, format="json", secure=True).status_code,
            400,
        )
        self.endpoint.is_active = False
        self.endpoint.save(update_fields=["is_active"])
        self.assertEqual(
            self.client.post(self.url(), {}, format="json", secure=True).status_code,
            503,
        )
        # A trusted fixture exercises status without contacting or granting a
        # real runtime. Exact workspace, environment and expiry still apply.
        ProjectMTLSEntitlement.objects.create(
            project=self.project, account=self.account, environment=self.project.environment,
            expires_at=contract.valid_until,
            outbound_verified_until=timezone.now()+timedelta(minutes=2),
            verified_contract_id=contract.pk,
            verified_handoff_epoch=self.project.django_admission_epoch,
        )
        self.authenticate(self.developer)
        self.assertEqual(
            self.client.post(self.url(), {}, format="json", secure=True).status_code,
            403,
        )
        self.authenticate(self.admin)
        self.assertEqual(
            self.client.post(
                self.url(self.other_project, self.other_endpoint), {}, format="json", secure=True,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                self.url(), {"generation": str(uuid4())}, format="json", secure=True,
            ).status_code,
            400,
        )
        response = self.client.post(self.url(), {}, format="json", secure=True)
        self.assertEqual(response.status_code, 202, response.data)
        self.assertTrue(response.data["activation_pending"])
        self.assertFalse(response.data["required"])
        self.assertFalse(response.data["delivery_authentication_enforced"])
        credential = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        requested_at = credential.activation_requested_at
        self.assertEqual(
            self.client.post(self.url(), {}, format="json", secure=True).status_code,
            202,
        )
        credential.refresh_from_db()
        self.assertEqual(credential.activation_requested_at, requested_at)
        # The shared endpoint serializer guards control, console and scoped
        # project/resource key updates, independently of caller identity.
        from rest_framework.exceptions import ValidationError

        from apps.webhooks.serializers import EndpointSerializer
        serializer = EndpointSerializer(self.endpoint, data={"is_active": True}, partial=True)
        serializer.is_valid(raise_exception=True)
        with self.assertRaises(ValidationError):
            serializer.save()
        self.assertFalse(Endpoint.objects.get(pk=self.endpoint.pk).is_active)
        self.assertEqual(self.client.delete(self.url(), secure=True).status_code, 200)
        credential.refresh_from_db()
        self.assertEqual(credential.activation_requested_at, requested_at)
        self.assertIsNone(credential.required_at)
        self.assertTrue(self.client.get(self.url(), secure=True).data["activation_pending"])
        old_generation = credential.generation
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200,
        )
        credential.refresh_from_db()
        self.assertNotEqual(credential.generation, old_generation)
        self.assertEqual(credential.activation_requested_at, requested_at)
        self.assertIsNone(credential.required_at)
        contract.valid_until = timezone.now() - timedelta(seconds=1)
        contract.save(update_fields=["valid_until"])
        self.assertFalse(self.client.get(self.url(), secure=True).data["activation_available"])
        self.assertEqual(
            self.client.post(self.url(), {}, format="json", secure=True).status_code, 403,
        )
        self.assertFalse(Endpoint.objects.get(pk=self.endpoint.pk).is_active)
        retired_id = self.endpoint.pk
        self.endpoint.delete()
        distinct = Endpoint.objects.create(
            project=self.project, name="Replacement", url="https://replacement.example.com",
        )
        self.assertNotEqual(retired_id, distinct.pk)
        self.assertFalse(EndpointMTLSCredential.objects.filter(endpoint=distinct).exists())


    def test_pending_retry_queue_is_bounded_and_does_not_starve_untouched_receivers(self):
        from apps.destinations.mtls_activation import _attempt_pending_requests

        agreement = self.grant()
        now = timezone.now()
        candidates = []
        generations = {}
        expected_worker = "fixture_mtls_worker"
        for index in range(6):
            endpoint = Endpoint.objects.create(
                project=self.project, name=f"Pending {index}",
                url=f"https://example.com/{index}", is_active=False,
            )
            self.assertEqual(
                self.client.put(self.url(endpoint=endpoint), identity(), format="json", secure=True)
                .status_code, 200,
            )
            credential = EndpointMTLSCredential.objects.get(endpoint=endpoint)
            credential.activation_requested_at = now + timedelta(seconds=index)
            credential.save(update_fields=["activation_requested_at"])
            candidates.append(endpoint.pk)
            generations[endpoint.pk] = credential.generation
        attempted = []
        def unavailable(_command, _target, publisher, opts, *, worker_login):
            self.assertEqual(publisher, "fixture")
            self.assertEqual(worker_login, expected_worker)
            self.assertEqual(opts["workspace"], self.account.pk)
            self.assertEqual(opts["project"], self.project.pk)
            self.assertEqual(opts["requested_generation"], generations[opts["destination"]])
            attempted.append(opts["destination"])
            raise CommandError("fixture receiver still draining")
        with patch(
            "apps.destinations.mtls_activation.Command._prepare", autospec=True,
            side_effect=unavailable,
        ):
            _attempt_pending_requests(
                None, self.account.pk, "fixture", now=timezone.now(), worker_login=expected_worker,
            )
            self.assertEqual(attempted, candidates[:4])
            attempted.clear()
            _attempt_pending_requests(
                None, self.account.pk, "fixture", now=timezone.now(), worker_login=expected_worker,
            )
            self.assertEqual(attempted[:2], candidates[-2:])
        self.assertEqual(
            EndpointMTLSCredential.objects.filter(
                endpoint_id__in=candidates, enterprise_contract=agreement,
                required_at__isnull=True, activation_last_attempt_at__isnull=False,
            ).count(), 6,
        )

    def test_prepare_rotate_revoke_and_redact(self):
        self.grant()
        first = identity()
        response = self.client.put(self.url(), first, format="json", secure=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["state"], "prepared")
        self.assertFalse(response.data["activation_available"])
        self.assertFalse(response.data["required"])
        self.assertFalse(response.data["delivery_authentication_enforced"])
        self.assertEqual(response["Cache-Control"], "private, no-store")
        credential = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        self.assertNotIn("BEGIN", credential.credential_ciphertext)
        self.assertNotIn(first["private_key_pem"], credential.credential_ciphertext)
        self.assertEqual(decrypt_client_identity(self.endpoint, credential), first)
        for data in (response.content, self.client.get(self.url(), secure=True).content):
            self.assertNotIn(b"PRIVATE KEY", data)
            self.assertNotIn(b"BEGIN CERTIFICATE", data)
        before = credential.generation

        replacement = identity()
        rotated = self.client.put(self.url(), replacement, format="json", secure=True)
        self.assertEqual(rotated.status_code, 200, rotated.data)
        credential.refresh_from_db()
        self.assertNotEqual(credential.generation, before)
        self.assertEqual(decrypt_client_identity(self.endpoint, credential), replacement)
        with self.assertRaises(ValueError):
            decrypt_client_identity(self.sibling_endpoint, credential)

        self.endpoint.url = "https://receiver.example.com/new-path"
        self.endpoint.save()
        self.assertEqual(self.client.get(self.url(), secure=True).data["state"], "receiver_changed")
        with self.assertRaises(ValueError):
            decrypt_client_identity(self.endpoint, credential)

        revoked = self.client.delete(self.url(), secure=True)
        self.assertEqual(revoked.status_code, 200, revoked.data)
        self.assertEqual(revoked.data["state"], "revoked")
        credential.refresh_from_db()
        self.assertEqual(credential.credential_ciphertext, "")
        with self.assertRaises(ValueError):
            decrypt_client_identity(self.endpoint, credential)
        events = WorkspaceAuditEvent.objects.filter(account=self.account).values_list(
            "metadata",
            flat=True,
        )
        self.assertEqual(len(events), 3)
        self.assertNotIn("PRIVATE KEY", str(list(events)))

    def test_entitlement_and_tenant_role_scope(self):
        sample = identity()
        self.assertEqual(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, 403
        )
        ProjectMTLSEntitlement.objects.create(
            project=self.project,
            account=self.account,
            environment=self.project.environment,
            expires_at=timezone.now() + timedelta(days=1),
        )
        enterprise_contract(self.foreign)
        self.assertEqual(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, 403
        )
        self.grant()
        for path in (
            self.url(self.other_project, self.other_endpoint),
            self.url(self.project, self.sibling_endpoint),
            self.url(self.project, self.other_endpoint),
        ):
            self.assertEqual(
                self.client.put(path, sample, format="json", secure=True).status_code, 404
            )
            self.assertEqual(self.client.get(path, secure=True).status_code, 404)
        self.authenticate(self.developer)
        self.assertEqual(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, 403
        )
        self.assertEqual(self.client.get(self.url(), secure=True).status_code, 403)
        self.authenticate(self.admin, mfa=False)
        self.assertIn(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, [401, 403]
        )
        _, api_key = APIKey.issue(project=self.project, name="project key")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {api_key}")
        self.assertEqual(
            self.client.put(self.url(), sample, format="json", secure=True).status_code, 401
        )
        self.assertEqual(EndpointMTLSCredential.objects.count(), 0)

    def test_commissioned_polling_cannot_prepare_read_or_revoke_http_client_identity(self):
        self.grant()
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        polling = Endpoint.objects.create(
            project=self.project,
            name="Polling",
            url="",
            transport=Endpoint.Transport.POLLING,
            auto_replay_epoch=None,
            auto_replay_preference=False,
        )
        path = self.url(self.project, polling)
        self.assertEqual(self.client.get(path, secure=True).status_code, 404)
        self.assertEqual(
            self.client.put(path, identity(), format="json", secure=True).status_code,
            404,
        )
        self.assertEqual(self.client.delete(path, secure=True).status_code, 404)
        self.assertFalse(EndpointMTLSCredential.objects.filter(endpoint=polling).exists())
        polling.refresh_from_db()
        self.assertEqual(polling.transport, Endpoint.Transport.POLLING)
        self.assertEqual(polling.signing_secret_ciphertext, "")
        self.assertEqual(polling.standard_signing_secret_ciphertext, "")

    def test_stale_session_and_insecure_transport_deny_credential_changes(self):
        self.grant()
        self.assertEqual(self.client.put(self.url(), identity(), format="json").status_code, 400)
        token = self.authenticate(self.admin)
        ControlToken.objects.filter(pk=token.pk).update(
            mfa_verified_at=timezone.now() - timedelta(minutes=25),
        )
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code,
            403,
        )
        self.assertEqual(EndpointMTLSCredential.objects.count(), 0)

    def test_invalid_material_rejected_without_secret_echo(self):
        self.grant()
        sample = identity()
        for data in (
            identity(expired=True),
            identity(client=False),
            {**sample, "private_key_pem": identity()["private_key_pem"]},
            {**sample, "private_key_pem": "garbage"},
            {**sample, "certificate_pem": "x" * 65537},
            {**sample, "activate": True},
        ):
            response = self.client.put(self.url(), data, format="json", secure=True)
            self.assertEqual(response.status_code, 400, response.data)
            self.assertNotIn(b"BEGIN PRIVATE KEY", response.content)
        self.assertEqual(EndpointMTLSCredential.objects.count(), 0)

    def test_entitlement_expiry_blocks_rotation_but_not_safe_revocation(self):
        grant = self.grant()
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        grant.status = grant.Status.REVOKED
        grant.save(update_fields=["status"])
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 403
        )
        self.assertFalse(self.client.get(self.url(), secure=True).data["entitled"])
        self.assertEqual(self.client.delete(self.url(), secure=True).data["state"], "revoked")

    def test_legacy_stage_command_cannot_create_commercial_entitlement(self):
        with self.assertRaises(CommandError):
            call_command(
                "stage_project_mtls",
                "--workspace",
                str(self.account.pk),
                "--project",
                str(self.project.pk),
                "--days",
                "30",
            )
        self.assertFalse(ProjectMTLSEntitlement.objects.exists())

    def test_same_enterprise_plan_is_not_restricted_to_selected_workspace_or_project(self):
        self.grant()
        enterprise_contract(self.foreign)
        self.assertFalse(ProjectMTLSEntitlement.objects.exists())
        for project, endpoint in (
            (self.project, self.endpoint),
            (self.sibling, self.sibling_endpoint),
        ):
            path = self.url(project, endpoint)
            self.assertTrue(self.client.get(path, secure=True).data["entitled"])
            self.assertEqual(
                self.client.put(path, identity(), format="json", secure=True).status_code, 200
            )
        self.assertEqual(
            self.client.get(
                self.url(self.other_project, self.other_endpoint), secure=True
            ).status_code,
            404,
        )
        AccountMembership.objects.create(
            account=self.foreign, user=self.admin, role=AccountMembership.Role.ADMIN
        )
        self.assertEqual(
            self.client.put(
                self.url(self.other_project, self.other_endpoint),
                identity(),
                format="json",
                secure=True,
            ).status_code,
            200,
        )
        self.assertFalse(ProjectMTLSEntitlement.objects.exists())

    def test_mtls_projection_scope_and_short_expiry(self):
        grant = self.grant()
        material = identity()
        issued = self.client.put(self.url(), material, format="json", secure=True)
        self.assertEqual(issued.status_code, 200)
        credential = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        key = b"g" * 32
        now = timezone.now()
        aad = f"hookstride:go-destination:v1:{self.project.pk}:{self.endpoint.pk}".encode()
        inner = os.urandom(12)
        inner += AESGCM(key).encrypt(
            inner,
            json.dumps(
                {
                    "url": self.endpoint.url,
                    "secret": "isolated-signing-fixture",
                    "auto_replay_policy": (b"r" * 32).hex(),
                }
            ).encode(),
            aad,
        )
        blob, policy = seal_mtls_projection(
            self.endpoint,
            credential,
            grant,
            inner,
            key,
            now=now,
        )
        self.assertEqual(len(policy), 32)
        self.assertNotEqual(policy, b"r" * 32)
        self.assertNotIn(b"PRIVATE KEY", blob)
        outer_aad = aad.replace(b":v1:", b":v4:")
        decoded = json.loads(AESGCM(key).decrypt(blob[:12], blob[12:], outer_aad))
        self.assertEqual(decoded["workspace"], str(self.account.pk))
        self.assertEqual(decoded["environment"], "production")
        self.assertEqual(base64.b64decode(decoded["delivery"]), inner)
        self.assertEqual(decoded["certificate_pem"], material["certificate_pem"])
        self.assertEqual(decoded["auto_replay_policy"], policy.hex())
        self.assertLessEqual(decoded["expires_at"] - decoded["issued_at"], 300)
        with self.assertRaises(ValueError):
            seal_mtls_projection(
                self.other_endpoint,
                credential,
                grant,
                inner,
                key,
                now=now,
            )
        grant.workspace = self.foreign
        with self.assertRaises(ValueError):
            seal_mtls_projection(self.endpoint, credential, grant, inner, key, now=now)
        grant.workspace = self.account
        grant.status = grant.Status.REVOKED
        with self.assertRaises(ValueError):
            seal_mtls_projection(self.endpoint, credential, grant, inner, key, now=now)
        grant.status = grant.Status.APPROVED
        self.endpoint.url = "https://receiver.example.com/changed"
        with self.assertRaises(ValueError):
            seal_mtls_projection(self.endpoint, credential, grant, inner, key, now=now)

    def test_replaced_contract_cannot_reuse_earlier_or_legacy_credential(self):
        first = self.grant()
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        credential = EndpointMTLSCredential.objects.get(endpoint=self.endpoint)
        self.assertEqual(credential.enterprise_contract_id, first.pk)
        first.status = first.Status.SUPERSEDED
        first.save(update_fields=["status"])
        replacement = self.grant()
        self.assertEqual(self.client.get(self.url(), secure=True).data["state"], "expired")
        # Even metadata relabelling cannot decrypt a former agreement's identity.
        credential.enterprise_contract = replacement
        with self.assertRaises(ValueError):
            decrypt_client_identity(self.endpoint, credential)
        self.assertEqual(
            self.client.put(self.url(), identity(), format="json", secure=True).status_code, 200
        )
        credential.refresh_from_db()
        self.assertEqual(credential.enterprise_contract_id, replacement.pk)
