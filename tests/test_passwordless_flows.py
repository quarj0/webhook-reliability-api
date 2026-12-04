"""Regression coverage for verified sign-in, RBAC, MFA and settlement integrity."""

import base64
import hashlib
import hmac
import json
import time
from datetime import timedelta
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.controlplane.google_oidc import verify_id_token
from apps.controlplane.mfa import _totp, check_code, has_mfa, start_enrollment
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    OAuthIdentity,
    WorkspaceInvitation,
)
from apps.controlplane.passwordless import (
    accept_invitation,
    consume_code,
    digest,
    issue_code,
    verified_user,
)
from apps.webhooks.models import Account, Project
from tests.project_fixtures import create_test_project, grant_test_team


@override_settings(
    DEBUG=True, SECRET_KEY="test-signing-key-with-enough-entropy-for-tests"
)
class PasswordlessTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    @patch("apps.controlplane.passwordless._mail")
    def test_signup_provisions_workspace_only_after_verification(self, mail):
        request = self.factory.post("/app/register/")
        challenge = issue_code(
            email="Test@example.com",
            workspace_name="Launch Studio",
            request=request,
        )
        self.assertEqual(get_user_model().objects.count(), 0)
        self.assertEqual(Account.objects.count(), 0)
        self.assertTrue(mail.called)
        self.assertEqual(len(challenge.code_digest), 64)
        # Extract test-only code from mocked provider payload, not from the database.
        body = mail.call_args.args[2]
        code = body.split("is ", 1)[1].split(".", 1)[0]
        self.assertRegex(code, r"\A[0-9]{8}\Z")
        result = consume_code(challenge_id=challenge.pk, code=code)
        user = verified_user(email=result.email, workspace_name=result.workspace_name)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.email, "test@example.com")
        self.assertEqual(Account.objects.get().name, "Launch Studio")
        self.assertFalse(Project.objects.exists())
        with self.assertRaises(ValidationError):
            consume_code(challenge_id=challenge.pk, code=code)

    @patch("apps.controlplane.passwordless._mail")
    @patch("apps.controlplane.passwordless.secrets.choice", side_effect="01234567")
    def test_numeric_email_code_keeps_leading_zeros(self, choice, mail):
        challenge = issue_code(email="test@example.com")
        self.assertEqual(choice.call_count, 8)
        self.assertTrue(all(call.args == ("0123456789",) for call in choice.call_args_list))
        self.assertIn("01234567", mail.call_args.args[2])
        self.assertEqual(consume_code(challenge_id=challenge.pk, code="01234567").pk, challenge.pk)

    @patch("apps.controlplane.passwordless._mail")
    def test_existing_alphanumeric_code_works_until_its_original_expiry(self, mail):
        legacy_code = "ABCD2345"
        challenge = issue_code(email="test@example.com")
        challenge.code_digest = digest(f"{challenge.email}:{legacy_code}")
        challenge.save(update_fields=["code_digest"])
        self.assertEqual(consume_code(challenge_id=challenge.pk, code=legacy_code).pk, challenge.pk)

    @patch("apps.controlplane.passwordless._mail")
    def test_wrong_code_attempts_are_persisted(self, mail):
        challenge = issue_code(email="test@example.com", request=None)
        for _ in range(5):
            with self.assertRaises(ValidationError):
                consume_code(challenge_id=challenge.pk, code="AAAAAAAA")
        challenge.refresh_from_db()
        self.assertEqual(challenge.attempts, 5)
        with self.assertRaises(ValidationError):
            consume_code(challenge_id=challenge.pk, code="ABCDEFGH")

    @patch("apps.controlplane.passwordless._mail")
    def test_latest_code_invalidates_older_code(self, mail):
        first = issue_code(email="test@example.com")
        cache.clear()
        second = issue_code(email="test@example.com")
        first.refresh_from_db()
        self.assertLessEqual(first.expires_at, timezone.now())
        self.assertNotEqual(first.pk, second.pk)

    def test_google_login_creates_workspace_and_reuses_subject(self):
        user = verified_user(
            email="new@gmail.com",
            google_subject="unique-sub",
            google_name="Amazing Developer",
        )
        self.assertEqual(Account.objects.get().name, "Amazing Developer")
        self.assertEqual(OAuthIdentity.objects.get(user=user).subject, "unique-sub")
        same = verified_user(email="new@gmail.com", google_subject="unique-sub")
        self.assertEqual(same.pk, user.pk)
        self.assertFalse(Project.objects.exists())

    def test_google_does_not_take_over_existing_email(self):
        verified_user(email="existing@example.com", workspace_name="Existing")
        with self.assertRaises(ValidationError):
            verified_user(email="existing@example.com", google_subject="other-google")

    @patch("apps.controlplane.passwordless._mail")
    def test_invite_acceptance_is_email_bound_and_single_use(self, mail):
        owner = verified_user(email="owner@example.com", workspace_name="Team")
        account = Account.objects.get()
        from apps.controlplane.passwordless import send_invitation

        grant_test_team(account)
        invitation = send_invitation(
            account=account,
            email="dev@example.com",
            role="developer",
            invited_by=owner,
            base_url="https://hooks.example.com",
        )
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        other = verified_user(email="other@example.com", workspace_name="Other")
        with self.assertRaises(ValidationError):
            accept_invitation(token=token, user=other)
        developer = verified_user(email="dev@example.com")
        membership = accept_invitation(token=token, user=developer)
        self.assertEqual(membership.account, account)
        self.assertEqual(membership.role, AccountMembership.Role.DEVELOPER)
        with self.assertRaises(ValidationError):
            accept_invitation(token=token, user=developer)
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.accepted_at)

    def test_mfa_enrollment_encrypted_and_replay_protected(self):
        user = verified_user(email="mfa@example.com", workspace_name="Workspace")
        uri, secret = start_enrollment(user)
        self.assertTrue(uri.startswith("otpauth://"))
        self.assertFalse(has_mfa(user))
        from apps.controlplane.models import UserMFA

        device = UserMFA.objects.get(user=user)
        self.assertNotIn(secret, device.encrypted_secret)
        code = _totp(secret, int(time.time()) // 30)
        recovery = check_code(user, code, enrolling=True)
        self.assertEqual(len(recovery), 10)
        self.assertTrue(has_mfa(user))
        with self.assertRaises(ValidationError):
            check_code(user, code)
        self.assertTrue(check_code(user, recovery[0]))
        with self.assertRaises(ValidationError):
            check_code(user, recovery[0])

    def test_privileged_control_tokens_require_mfa_issuance(self):
        from apps.controlplane.models import ControlToken

        user = verified_user(email="owner@example.com", workspace_name="Company")
        expires = timezone.now() + timedelta(hours=2)
        _, old_token = ControlToken.issue(
            user=user, name="Legacy token", expires_at=expires
        )
        response = self.client.get(
            "/control/v1/me/", HTTP_AUTHORIZATION=f"Bearer {old_token}"
        )
        self.assertEqual(response.status_code, 401)

        from apps.controlplane.mfa import _totp, check_code, start_enrollment

        _, secret = start_enrollment(user)
        check_code(user, _totp(secret, int(time.time()) // 30), enrolling=True)
        _, verified_token = ControlToken.issue(
            user=user,
            name="Verified token",
            expires_at=expires,
            mfa_verified=True,
        )
        response = self.client.get(
            "/control/v1/me/", HTTP_AUTHORIZATION=f"Bearer {verified_token}"
        )
        self.assertEqual(response.status_code, 200)

    @patch("apps.controlplane.passwordless._mail")
    def test_member_removal_revokes_pending_invitations(self, mail):
        owner = verified_user(email="owner@example.com", workspace_name="Workspace")
        target = verified_user(email="member@example.com")
        account = Account.objects.get(name="Workspace")
        member = AccountMembership.objects.create(
            user=target, account=account, role=AccountMembership.Role.DEVELOPER
        )
        # Simulate an invitation already pending before a member was removed.
        invitation = WorkspaceInvitation.objects.create(
            account=account,
            email=target.email,
            role="viewer",
            token_digest=digest("test-invite"),
            invited_by=owner,
            expires_at=timezone.now() + timedelta(days=1),
        )
        from apps.controlplane.workspace_views import update_member

        request = self.factory.post(
            "/app/workspaces/team/member/", {"action": "remove"}
        )
        request.user = owner
        # RequestFactory does not run SessionMiddleware or MessageMiddleware.
        # Mirror the actual middleware stack before testing a message-using view.
        from django.contrib.messages.middleware import MessageMiddleware
        from django.contrib.sessions.middleware import SessionMiddleware

        SessionMiddleware(lambda req: None).process_request(request)
        MessageMiddleware(lambda req: None).process_request(request)
        response = update_member(request, account.pk, member.pk)
        self.assertEqual(response.status_code, 302)
        self.assertIn(
            "Team membership updated.",
            [str(message) for message in request._messages],
        )
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.revoked_at)
        with self.assertRaises(ValidationError):
            accept_invitation(token="test-invite", user=target)

    def test_mfa_assurance_is_session_bound_and_controls_token_issuance(self):
        from django.test import Client

        user = verified_user(
            email="owner-two-sessions@example.com", workspace_name="Team"
        )
        second_browser = Client()
        self.client.force_login(user)
        second_browser.force_login(user)

        # Enrolling in one browser must NOT confer MFA assurance on the other.
        start = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(start.status_code, 200)
        secret = start.json()["secret"]
        code = _totp(secret, int(time.time()) // 30)
        confirmed = self.client.post(
            "/app/mfa/setup/confirm/", {"code": code}, secure=True
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(
            self.client.get("/app/tokens/new/", secure=True).status_code, 200
        )

        blocked = second_browser.get("/app/tokens/new/", secure=True)
        self.assertRedirects(blocked, "/app/mfa/", fetch_redirect_response=False)
        self.assertFalse(second_browser.session.get("auth_mfa_verified_user_id"))
        # A TOTP from the first session is consumed; one-use recovery works.
        recovery = confirmed.json()["recovery_codes"][0]
        response = second_browser.post("/app/mfa/", {"code": recovery}, secure=True)
        self.assertRedirects(response, "/app/", fetch_redirect_response=False)
        self.assertEqual(
            second_browser.get("/app/tokens/new/", secure=True).status_code, 200
        )
        self.assertEqual(self.client.session["auth_mfa_verified_user_id"], str(user.pk))

    def test_privileged_session_without_mfa_cannot_access_dashboard(self):
        user = verified_user(email="needs-mfa@example.com", workspace_name="Team")
        self.client.force_login(user)
        self.assertRedirects(
            self.client.get("/app/", secure=True),
            "/app/mfa/setup/",
            fetch_redirect_response=False,
        )

    def test_dashboard_brand_links_to_dashboard_not_docs(self):
        user = verified_user(
            email="logo-navigation@example.com", workspace_name="Example"
        )
        self.client.force_login(user)
        started = self.client.post("/app/mfa/setup/start/", secure=True)
        code = _totp(started.json()["secret"], int(time.time()) // 30)
        self.client.post("/app/mfa/setup/confirm/", {"code": code}, secure=True)
        response = self.client.get("/app/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Hookstride dashboard"')
        self.assertContains(response, 'class="console-brand" href="/app/"')

    def test_mfa_setup_qr_and_recovery_download_controls(self):
        from django.contrib.staticfiles import finders

        user = verified_user(email="qr@example.com", workspace_name="Example")
        self.client.force_login(user)
        response = self.client.get("/app/mfa/setup/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="mfa-qr"')
        self.assertContains(response, 'id="mfa-secret"')
        self.assertContains(response, 'id="download-recovery"')
        self.assertContains(response, "Skip for now")
        self.assertNotContains(response, "otpauth://")
        self.assertIsNotNone(finders.find("dashboard/mfa-setup.js"))
        self.assertIsNotNone(finders.find("vendor/qrcode.mjs"))

    def test_enrolled_authenticator_link_opens_security_status_page(self):
        user = verified_user(email="secured@example.com", workspace_name="Example")
        self.client.force_login(user)
        issued = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(issued.status_code, 200)
        token = _totp(issued.json()["secret"], int(time.time()) // 30)
        confirmed = self.client.post(
            "/app/mfa/setup/confirm/", {"code": token}, secure=True
        )
        self.assertEqual(confirmed.status_code, 200)
        response = self.client.get("/app/mfa/setup/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your authenticator is active")
        self.assertContains(response, "Recovery codes were shown once")
        self.assertContains(response, "Contact account support")
        self.assertContains(response, "Authenticator")
        self.assertNotContains(response, issued.json()["secret"])
        self.assertNotContains(response, 'id="generate"')
        dashboard = self.client.get("/app/", secure=True)
        self.assertContains(dashboard, 'href="/app/mfa/setup/"')

    def test_provisioning_uri_contains_identical_manual_secret(self):
        from urllib.parse import parse_qs, urlsplit

        user = verified_user(email="same@example.com", workspace_name="Example")
        uri, secret = start_enrollment(user)
        self.assertEqual(parse_qs(urlsplit(uri).query)["secret"], [secret])
        self.assertEqual(parse_qs(urlsplit(uri).query)["issuer"], ["Hookstride"])
        self.assertTrue(uri.startswith("otpauth://totp/Hookstride"))

    def test_deferred_security_page_never_unlocks_owner_workspace(self):
        user = verified_user(email="pending@example.com", workspace_name="Example")
        self.client.force_login(user)
        response = self.client.get("/app/security/pending/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "LIMITED ACCESS")
        self.assertNotContains(response, "whrctl_")
        self.assertRedirects(
            self.client.get("/app/", secure=True),
            "/app/mfa/setup/",
            fetch_redirect_response=False,
        )
        self.assertRedirects(
            self.client.post("/app/projects/create/", secure=True),
            "/app/mfa/setup/",
            fetch_redirect_response=False,
        )

    def test_deferred_page_requires_login(self):
        response = self.client.get("/app/security/pending/", secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/app/login/", response["Location"])

    def test_viewer_can_use_dashboard_without_mfa(self):
        user = verified_user(email="viewer@example.com", workspace_name="Example")
        AccountMembership.objects.filter(user=user).update(
            role=AccountMembership.Role.VIEWER
        )
        self.client.force_login(user)
        self.assertEqual(self.client.get("/app/", secure=True).status_code, 200)

    def test_mfa_enrollment_get_never_returns_secret(self):
        user = verified_user(email="mfaadmin@example.com", workspace_name="Workspace")
        self.client.force_login(user)
        response = self.client.get("/app/mfa/setup/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "otpauth://")
        from apps.controlplane.models import UserMFA

        self.assertFalse(UserMFA.objects.filter(user=user).exists())

    @patch("apps.controlplane.billing._plan_catalog")
    def test_paid_plan_switch_cannot_reuse_cheaper_prepaid_period(self, catalog):
        owner = verified_user(email="owner@example.com", workspace_name="Company")
        project = create_test_project(owner)
        subscription = project.subscription
        subscription.plan_code = "basic"
        subscription.current_period_end = timezone.now() + timedelta(days=40)
        subscription.save(update_fields=["plan_code", "current_period_end"])
        catalog.return_value = {
            "pro": {
                "amount_minor": 2000,
                "amount_major": 20,
                "currency": "GHS",
                "monthly_event_quota": 20000,
            }
        }
        self.client.force_login(owner)
        started = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(started.status_code, 200)
        code = _totp(started.json()["secret"], int(time.time()) // 30)
        enrolled = self.client.post(
            "/app/mfa/setup/confirm/", {"code": code}, secure=True
        )
        self.assertEqual(enrolled.status_code, 200)
        response = self.client.post(
            f"/app/projects/{project.pk}/billing/checkout/",
            data={"plan_code": "pro"},
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(BillingRecord.objects.count(), 0)

    def test_payment_webhook_rejects_unsigned_events(self):
        response = self.client.post(
            "/billing/webhooks/paystack/",
            data='{"event":"charge.success"}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    @override_settings(PAYSTACK_SECRET_KEY="ps_test_signing_key")
    @patch("apps.controlplane.billing._paystack")
    @patch("apps.controlplane.billing._plan_catalog")
    def test_paid_plan_requires_verified_amount_and_is_idempotent(
        self, catalog, verify
    ):
        catalog.return_value = {
            "pro": {
                "amount_minor": 2000,
                "currency": "GHS",
                "monthly_event_quota": 20000,
            }
        }
        owner = verified_user(email="payer@example.com", workspace_name="Company")
        project = create_test_project(owner)
        record = BillingRecord.objects.create(
            subscription=project.subscription,
            provider="direct",
            external_id="whr_1234",
            plan_code="pro",
            amount_minor=2000,
            currency="GHS",
            status="pending",
            occurred_at=timezone.now(),
        )
        verify.return_value = {
            "status": "success",
            "reference": "whr_1234",
            "amount": 2000,
            "currency": "GHS",
        }
        payload = json.dumps(
            {"event": "charge.success", "data": {"reference": "whr_1234"}}
        ).encode()
        signature = hmac.new(
            b"ps_test_signing_key", payload, hashlib.sha512
        ).hexdigest()
        for _ in range(2):
            response = self.client.post(
                "/billing/webhooks/paystack/",
                data=payload,
                content_type="application/json",
                HTTP_X_PAYSTACK_SIGNATURE=signature,
            )
            self.assertEqual(response.status_code, 200)
        project.refresh_from_db()
        self.assertEqual(project.monthly_event_quota, 20000)
        record.refresh_from_db()
        self.assertEqual(record.status, BillingRecord.Status.SUCCEEDED)


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


@override_settings(DEBUG=True)
class GoogleIdTokenTestCase(TestCase):
    @patch("apps.controlplane.google_oidc.httpx.get")
    def test_unknown_kid_refreshes_cached_jwks_once(self, fetch):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub = key.public_key().public_numbers()
        kid = "rotated-key"
        good_jwks = {
            "keys": [
                {
                    "kty": "RSA",
                    "kid": kid,
                    "alg": "RS256",
                    "use": "sig",
                    "n": _b64(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")),
                    "e": _b64(pub.e.to_bytes((pub.e.bit_length() + 7) // 8, "big")),
                }
            ]
        }
        cache.set("auth:google:jwks", {"keys": []}, timeout=1800)
        fetch.return_value.json.return_value = good_jwks
        now = int(time.time())
        claims = {
            "iss": "https://accounts.google.com",
            "aud": "client-id",
            "nonce": "nonce",
            "exp": now + 300,
            "iat": now,
            "sub": "stable-id",
            "email": "user@gmail.com",
            "email_verified": True,
        }
        head = _b64(json.dumps({"alg": "RS256", "kid": kid}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        token = f"{head}.{body}.{_b64(sig)}"
        result = verify_id_token(token, audience="client-id", nonce="nonce")
        self.assertEqual(result["sub"], "stable-id")
        fetch.assert_called_once()
        self.assertEqual(cache.get("auth:google:jwks"), good_jwks)

        cache.set("auth:google:jwks", {"keys": []}, timeout=1800)
        fetch.reset_mock()
        fetch.return_value.json.return_value = {"keys": []}
        with self.assertRaises(ValidationError):
            verify_id_token(token, audience="client-id", nonce="nonce")
        fetch.assert_called_once()

    def test_valid_signed_google_identity_and_nonce_validation(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pub = key.public_key().public_numbers()
        kid = "test-kid"
        jwks = {
            "keys": [
                {
                    "kty": "RSA",
                    "kid": kid,
                    "alg": "RS256",
                    "use": "sig",
                    "n": _b64(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")),
                    "e": _b64(pub.e.to_bytes((pub.e.bit_length() + 7) // 8, "big")),
                }
            ]
        }
        claims = {
            "iss": "https://accounts.google.com",
            "aud": "client-id",
            "nonce": "expected-nonce",
            "exp": int(time.time()) + 300,
            "iat": int(time.time()),
            "sub": "google-stable-sub",
            "email": "user@gmail.com",
            "email_verified": True,
        }
        head = _b64(json.dumps({"alg": "RS256", "kid": kid}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        token = f"{head}.{body}.{_b64(sig)}"
        cache.set("auth:google:jwks", jwks, timeout=120)
        self.assertEqual(
            verify_id_token(token, audience="client-id", nonce="expected-nonce")["sub"],
            "google-stable-sub",
        )
        with self.assertRaises(ValidationError):
            verify_id_token(token, audience="client-id", nonce="wrong-nonce")
