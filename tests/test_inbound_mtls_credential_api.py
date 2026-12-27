"""Scoped dormant inbound credential lifecycle and projection tests."""

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.destinations.inbound_mtls_issuer import DOMAIN, issuer_authorizer
from apps.destinations.inbound_mtls_projection import read_inbound_mtls_projection
from apps.destinations.models import InboundMTLSCredential, ProjectMTLSEntitlement
from apps.webhooks.models import Account, Project
from tests.enterprise_fixtures import enterprise_contract
from tests.test_destination_mtls_preparation import identity


class InboundMTLSCredentialTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.admin = users.objects.create_user(username="inbound-mtls-admin")
        self.dev = users.objects.create_user(username="inbound-mtls-developer")
        self.account = Account.objects.create(name="Workspace", slug="inbound-mtls")
        self.other_account = Account.objects.create(name="Other", slug="other-mtls")
        self.project = Project.objects.create(account=self.account, name="Project", slug="project")
        self.other = Project.objects.create(account=self.other_account, name="Other", slug="other")
        self.sibling = Project.objects.create(account=self.account, name="Sibling", slug="sibling")
        AccountMembership.objects.create(
            account=self.account,
            user=self.admin,
            role=AccountMembership.Role.ADMIN,
        )
        AccountMembership.objects.create(
            account=self.account,
            user=self.dev,
            role=AccountMembership.Role.DEVELOPER,
        )
        UserMFA.objects.create(
            user=self.admin,
            encrypted_secret="fixture",
            confirmed_at=timezone.now(),
        )
        self.client = APIClient()
        self.login(self.admin)

    def login(self, user, mfa=True):
        _, raw = ControlToken.issue(
            user=user,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=mfa,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")

    def url(self, project=None):
        return f"/control/v2/projects/{(project or self.project).pk}/mtls/inbound/"

    def input(self):
        return {
            "name": "Client fixture",
            "certificate_pem": identity()["certificate_pem"],
            "expires_days": 30,
        }

    def grant(self):
        return enterprise_contract(self.account, expires_at=timezone.now() + timedelta(hours=1))

    def test_preparation_one_time_token_and_bounded_projection(self):
        grant = self.grant()
        data = self.input()
        result = self.client.post(self.url(), data, format="json", secure=True)
        self.assertEqual(result.status_code, 201, result.data)
        token = result.data["token"]
        self.assertRegex(token, r"^whmtls_[a-f0-9]{64}$")
        self.assertFalse(result.data["runtime_available"])
        row = InboundMTLSCredential.objects.get(project=self.project)
        self.assertEqual(row.external_digest, hashlib.sha256(token.encode()).hexdigest())
        self.assertNotEqual(row.internal_digest, row.external_digest)
        self.assertLessEqual(row.expires_at, grant.valid_until)
        summary = self.client.get(self.url(), secure=True)
        self.assertEqual(summary.status_code, 200)
        self.assertNotIn(token.encode(), summary.content)
        self.assertNotIn(row.internal_digest.encode(), summary.content)
        self.assertNotIn(row.external_digest.encode(), summary.content)
        self.assertNotIn(b"BEGIN CERTIFICATE", summary.content)
        self.assertEqual(summary["Cache-Control"], "private, no-store")
        now = timezone.now()
        projection = read_inbound_mtls_projection(self.project, now=now)
        self.assertEqual(len(projection), 1)
        proof = projection[0]
        self.assertEqual(proof.workspace, self.account.pk)
        self.assertEqual(proof.project, self.project.pk)
        self.assertEqual(proof.environment, "production")
        self.assertEqual(proof.generation, row.generation)
        self.assertEqual(proof.external_digest, bytes.fromhex(row.external_digest))
        self.assertLessEqual(proof.expires_at, now + timedelta(minutes=5))
        self.assertEqual(read_inbound_mtls_projection(self.other, now=now), ())
        for target in (self.other, self.sibling):
            path = self.url(target) + f"credentials/{row.pk}/"
            self.assertEqual(self.client.delete(path, secure=True).status_code, 404)
        revoke = self.client.delete(self.url() + f"credentials/{row.pk}/", secure=True)
        self.assertEqual(revoke.status_code, 200)
        self.assertEqual(read_inbound_mtls_projection(self.project, now=now), ())

    def test_denied_input_and_scope_have_no_credential_mutation(self):
        sample = self.input()
        self.assertEqual(
            self.client.post(self.url(), sample, format="json", secure=True).status_code, 403
        )
        grant = self.grant()
        self.assertEqual(
            self.client.post(self.url(self.other), sample, format="json", secure=True).status_code,
            404,
        )
        invalid = {**sample, "certificate_pem": identity(client=False)["certificate_pem"]}
        self.assertEqual(
            self.client.post(self.url(), invalid, format="json", secure=True).status_code, 400
        )
        invalid = {**sample, "private_key_pem": "not allowed"}
        self.assertEqual(
            self.client.post(self.url(), invalid, format="json", secure=True).status_code, 400
        )
        self.login(self.dev)
        self.assertEqual(
            self.client.post(self.url(), sample, format="json", secure=True).status_code, 403
        )
        self.login(self.admin, mfa=False)
        self.assertIn(
            self.client.post(self.url(), sample, format="json", secure=True).status_code, [401, 403]
        )
        self.login(self.admin)
        grant.status = grant.Status.REVOKED
        grant.save(update_fields=["status"])
        self.assertEqual(
            self.client.post(self.url(), sample, format="json", secure=True).status_code, 403
        )
        self.assertFalse(InboundMTLSCredential.objects.exists())

    def test_same_canonical_contract_allows_sibling_but_not_foreign_project(self):
        self.grant()
        for project in (self.project, self.sibling):
            result = self.client.post(self.url(project), self.input(), format="json", secure=True)
            self.assertEqual(result.status_code, 201)
        enterprise_contract(self.other_account)
        self.assertEqual(
            self.client.post(
                self.url(self.other), self.input(), format="json", secure=True
            ).status_code,
            404,
        )
        self.assertFalse(ProjectMTLSEntitlement.objects.exists())

    def test_replaced_contract_cannot_republish_prior_token(self):
        first = self.grant()
        self.assertEqual(
            self.client.post(self.url(), self.input(), format="json", secure=True).status_code, 201
        )
        first.status = first.Status.SUPERSEDED
        first.save(update_fields=["status"])
        replacement = self.grant()
        self.assertEqual(read_inbound_mtls_projection(self.project, now=timezone.now()), ())
        result = self.client.post(self.url(), self.input(), format="json", secure=True)
        self.assertEqual(result.status_code, 201)
        row = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
        self.assertEqual(row.enterprise_contract_id, replacement.pk)
        self.assertEqual(len(read_inbound_mtls_projection(self.project, now=timezone.now())), 1)


    def csr_fixture(self):
        client_key = ec.generate_private_key(ec.SECP256R1())
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "local only")]))
            .sign(client_key, hashes.SHA256())
        )
        return {
            "name": "Managed client",
            "csr_pem": csr.public_bytes(serialization.Encoding.PEM).decode(),
            "expires_days": 7,
        }, client_key

    @override_settings(SECRET_KEY="fixture-only-csr-issuer-" * 3)
    def test_managed_csr_issuer_flex_team_exact_scope_and_public_leaf(self):
        ca_key = ec.generate_private_key(ec.SECP256R1())
        now = timezone.now()
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "disposable issuer")])
        ca = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                critical=True,
            )
            .sign(ca_key, hashes.SHA256())
        )
        data, client_key = self.csr_fixture()
        observed = []

        async def synthetic_issuer(body, signature):
            issuer_authorizer().public_key().verify(
                base64.urlsafe_b64decode(signature + "=="), DOMAIN + body,
            )
            command = json.loads(body)
            self.assertEqual(command["project_id"], str(self.project.pk))
            self.assertEqual(command["workspace_id"], str(self.account.pk))
            self.assertEqual(command["authority_kind"], "subscription")
            self.assertTrue(command["authority_epoch"])
            csr = x509.load_der_x509_csr(
                base64.urlsafe_b64decode(command["csr_der"] + "==")
            )
            self.assertTrue(csr.is_signature_valid)
            self.assertEqual(
                csr.public_key().public_numbers(), client_key.public_key().public_numbers()
            )
            observed.append(command)
            cert = (
                x509.CertificateBuilder()
                .subject_name(x509.Name([
                    x509.NameAttribute(NameOID.COMMON_NAME, command["request_id"])
                ]))
                .issuer_name(ca_name)
                .public_key(csr.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(seconds=30))
                .not_valid_after(datetime.fromtimestamp(command["expires_at"], UTC))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(
                    x509.KeyUsage(True, False, False, False, False, False, False, False, False),
                    critical=True,
                )
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), False)
                .sign(ca_key, hashes.SHA256())
            )
            return cert.public_bytes(serialization.Encoding.PEM).decode()

        with (
            patch("apps.destinations.inbound_mtls_issuer._issuer_ca", return_value=ca),
            patch("apps.destinations.inbound_mtls_issuer._issue", side_effect=synthetic_issuer)
            as issue,
        ):
            self.assertEqual(
                self.client.post(self.url(), data, format="json", secure=True).status_code, 403
            )
            for plan in ("flex", "team"):
                purchase = ProjectSubscription.objects.create(
                    project=self.project,
                    provider="direct",
                    plan_code=plan,
                    status="active",
                    metadata={"flex_credits": 25000},
                    current_period_end=now + timedelta(hours=2) if plan == "team" else None,
                )
                result = self.client.post(self.url(), data, format="json", secure=True)
                self.assertEqual(result.status_code, 201, result.data)
                self.assertEqual(observed[-1]["authority_id"], str(purchase.pk))
                cert = x509.load_pem_x509_certificate(result.data["certificate_pem"].encode())
                cert.verify_directly_issued_by(ca)
                row = InboundMTLSCredential.objects.get(pk=result.data["credential"]["id"])
                self.assertEqual(
                    row.certificate_fingerprint, cert.fingerprint(hashes.SHA256()).hex()
                )
                self.assertEqual(row.paid_subscription_id, purchase.pk)
                if purchase.current_period_end:
                    self.assertLessEqual(row.expires_at, purchase.current_period_end)
                self.assertFalse(result.data["runtime_available"])
                self.assertNotIn(b"PRIVATE KEY", result.content)
                self.assertEqual(
                    self.client.delete(
                        self.url() + f"credentials/{row.pk}/", secure=True,
                    ).status_code,
                    200,
                )
                purchase.delete()
            self.assertEqual(issue.call_count, 2)
            ProjectSubscription.objects.create(
                project=self.project, provider="direct", plan_code="team", status="active",
                current_period_end=now + timedelta(hours=2),
            )

            async def appended_receipt(body, signature):
                return await synthetic_issuer(body, signature) + "unexpected trailing data"

            with patch(
                "apps.destinations.inbound_mtls_issuer._issue", side_effect=appended_receipt,
            ):
                result = self.client.post(self.url(), data, format="json", secure=True)
                self.assertEqual(result.status_code, 503)
                self.assertNotIn("whmtls_", str(result.data))
                self.assertEqual(InboundMTLSCredential.objects.count(), 2)


    def test_managed_csr_validation_and_unavailable_issuer_no_token(self):
        self.grant()
        data, _ = self.csr_fixture()
        with patch("apps.destinations.inbound_mtls_issuer._issuer_ca", side_effect=OSError):
            for invalid in (
                {**data, "private_key_pem": "not accepted"},
                {**data, "certificate_pem": self.input()["certificate_pem"]},
                {**data, "csr_pem": "invalid"},
                {**data, "expires_days": 31},
            ):
                self.assertEqual(
                    self.client.post(self.url(), invalid, format="json", secure=True).status_code,
                    400,
                )
            result = self.client.post(self.url(), data, format="json", secure=True)
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("whmtls_", str(result.data))
            self.assertEqual(
                self.client.post(
                    self.url(self.other), data, format="json", secure=True,
                ).status_code,
                404,
            )
            self.login(self.dev)
            self.assertEqual(
                self.client.post(self.url(), data, format="json", secure=True).status_code, 403
            )
        self.assertFalse(InboundMTLSCredential.objects.exists())

    def test_managed_csr_late_identity_changes_are_denied_before_token(self):
        self.grant()
        data, _ = self.csr_fixture()

        def mutate(mode):
            if mode == "expired":
                ControlToken.objects.filter(user=self.admin).update(
                    expires_at=timezone.now() - timedelta(seconds=1)
                )
            elif mode == "revoked":
                ControlToken.objects.filter(user=self.admin).update(
                    revoked_at=timezone.now()
                )
            elif mode == "stale_mfa":
                ControlToken.objects.filter(user=self.admin).update(
                    mfa_verified_at=timezone.now() - timedelta(minutes=21)
                )
            elif mode == "inactive":
                get_user_model().objects.filter(pk=self.admin.pk).update(is_active=False)
            elif mode == "role":
                AccountMembership.objects.filter(account=self.account, user=self.admin).update(
                    role=AccountMembership.Role.DEVELOPER
                )
            return "public fixture", "a" * 64, timezone.now() + timedelta(minutes=5), "1"

        for mode in ("expired", "revoked", "stale_mfa", "inactive", "role"):
            with self.subTest(mode=mode):
                with patch(
                    "apps.destinations.inbound_mtls_api.issue_client_certificate",
                    side_effect=lambda *args, mode=mode, **kwargs: mutate(mode),
                ) as issuer:
                    result = self.client.post(self.url(), data, format="json", secure=True)
                self.assertIn(result.status_code, (401, 403, 404), result.data)
                self.assertEqual(issuer.call_count, 1)
                self.assertNotIn("whmtls_", str(result.data))
                self.assertFalse(InboundMTLSCredential.objects.exists())
