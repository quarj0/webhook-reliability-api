"""Regression tests: login cannot register an account or enroll MFA."""
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.controlplane.models import EmailChallenge
from apps.security.passwordless import verified_user


@override_settings(
    DEBUG=True,
    GOOGLE_OAUTH_CLIENT_ID="tests-google-client",
    GOOGLE_OAUTH_CLIENT_SECRET="tests-google-secret",
)
class AuthenticationIntentTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("apps.security.passwordless._mail")
    def test_unregistered_email_signin_does_not_send_code_or_create_mfa(self, mail):
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": "missing@example.com"},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["expires_in"], 600)
        self.assertTrue(response.json()["challenge"])
        self.assertFalse(EmailChallenge.objects.exists())
        self.assertFalse(get_user_model().objects.exists())
        mail.assert_not_called()
        denied = self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.json()["challenge"], "code": "ABCDEFGH"},
            content_type="application/json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(denied.status_code, 400)
        self.assertFalse(get_user_model().objects.exists())
        self.assertNotIn("requires_mfa", denied.json())

    @patch("apps.security.passwordless._mail")
    def test_legacy_login_for_unknown_email_never_delivers_or_creates(self, mail):
        response = self.client.post(
            "/app/login/", {"email": "missing@example.com"}, secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/app/verify/?challenge=", response["Location"])
        self.assertFalse(EmailChallenge.objects.exists())
        self.assertFalse(get_user_model().objects.exists())
        mail.assert_not_called()

    @patch("apps.security.passwordless._mail")
    def test_registered_account_email_login_sends_code_and_enforces_mfa(self, mail):
        user = verified_user(email="existing@example.com", workspace_name="Company")
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": "existing@example.com"},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EmailChallenge.objects.count(), 1)
        mail.assert_called_once()
        body = mail.call_args.args[2]
        code = re.search(r"code is ([A-Z2-9]{8})", body).group(1)
        verified = self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.json()["challenge"], "code": code},
            content_type="application/json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(verified.status_code, 202, verified.content)
        self.assertTrue(verified.json()["requires_mfa"])
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(user.username, "existing@example.com")

    @patch("apps.security.passwordless._mail")
    def test_explicit_signup_still_provisions_after_verification(self, mail):
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": "new@example.com", "workspace_name": "New workspace"},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user_model().objects.count(), 0)
        code = re.search(r"code is ([A-Z2-9]{8})", mail.call_args.args[2]).group(1)
        verified = self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.json()["challenge"], "code": code},
            content_type="application/json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(verified.status_code, 202, verified.content)
        self.assertEqual(get_user_model().objects.count(), 1)

    @patch("apps.security.google_api.verify_id_token")
    def test_unregistered_google_signin_rejected_without_mfa_or_user(self, verify):
        verify.return_value = {
            "sub": "google-new", "email": "unknown@gmail.com", "name": "Nobody",
        }
        response = self.client.post(
            "/control/v1/auth/google/verify/",
            {"id_token": "x" * 150, "nonce": "a" * 44},
            content_type="application/json", secure=True,
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("isn't associated", response.content.decode())
        self.assertFalse(get_user_model().objects.exists())
        self.assertNotIn("requires_mfa", response.json())

    @patch("apps.security.google_api.verify_id_token")
    def test_explicit_google_signup_can_provision_and_then_enroll_mfa(self, verify):
        verify.return_value = {
            "sub": "google-new", "email": "unknown@gmail.com", "name": "Member",
        }
        response = self.client.post(
            "/control/v1/auth/google/verify/",
            {"id_token": "x" * 150, "nonce": "a" * 44, "signup": True},
            content_type="application/json", secure=True,
        )
        self.assertEqual(response.status_code, 202, response.content)
        self.assertTrue(response.json()["requires_mfa"])
        self.assertEqual(get_user_model().objects.count(), 1)
