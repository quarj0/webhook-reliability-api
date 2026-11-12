"""Google sign-in must reuse Django's verified identity and MFA protections."""

from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import AccountMembership
from apps.security.passwordless import verified_user


@override_settings(
    DEBUG=True,
    GOOGLE_OAUTH_CLIENT_ID="next-client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="next-client-secret",
)
class NextGoogleLoginTests(TestCase):
    url = "/control/v1/auth/google/verify/"
    payload = {"id_token": "x" * 150, "nonce": "a" * 44}

    def setUp(self):
        cache.clear()

    @patch("apps.security.google_api.verify_id_token")
    def test_google_signup_never_skips_owner_mfa(self, verify):
        verify.return_value = {
            "sub": "google-new-sub",
            "email": "new@example.com",
            "name": "New Developer",
        }
        response = self.client.post(
            self.url,
            {**self.payload, "signup": True},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.json()["requires_mfa"])
        self.assertTrue(response.json()["enrollment_required"])
        self.assertNotIn("token", response.json())
        verify.assert_called_once_with(
            "x" * 150, audience="next-client-id", nonce="a" * 44
        )

    @patch("apps.security.google_api.verify_id_token")
    def test_existing_unlinked_email_cannot_be_taken_over(self, verify):
        verified_user(email="existing@example.com", workspace_name="Existing workspace")
        verify.return_value = {
            "sub": "unlinked-google",
            "email": "existing@example.com",
        }
        response = self.client.post(
            self.url, self.payload, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("token", response.json())

    @patch("apps.security.google_api.verify_id_token")
    def test_rejected_google_token_never_logs_in(self, verify):
        verify.side_effect = ValidationError("Could not verify Google identity.")
        response = self.client.post(
            self.url, self.payload, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("token", response.json())

    @patch("apps.security.google_api.verify_id_token")
    def test_linked_unprivileged_member_receives_token(self, verify):
        user = verified_user(
            email="linked@example.com",
            google_subject="linked-google",
            google_name="Linked",
        )
        membership = AccountMembership.objects.get(user=user)
        membership.role = AccountMembership.Role.DEVELOPER
        membership.save(update_fields=["role"])
        verify.return_value = {"sub": "linked-google", "email": "linked@example.com"}
        response = self.client.post(
            self.url, self.payload, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["token"])

    def test_nextjs_google_signup_intent_is_preserved(self):
        root = Path(__file__).resolve().parents[1] / "frontend" / "src"
        login = (root / "app/login/login-client.tsx").read_text()
        self.assertIn("LoginClient", (root / "app/login/page.tsx").read_text())
        start = (root / "app/api/auth/google/start/route.ts").read_text()
        callback = (root / "app/api/auth/google/callback/route.ts").read_text()
        self.assertIn('googleLoginUrl + "?intent=signup"', login)
        self.assertIn('searchParams.get("intent") === "signup"', start)
        self.assertIn("signup,\n        createdAt: Date.now()", start)
        self.assertIn("signup: state.signup === true", callback)

    def test_unconfigured_or_malformed_login_is_rejected(self):
        response = self.client.post(
            self.url, {"nonce": "x"}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        with override_settings(GOOGLE_OAUTH_CLIENT_ID=""):
            response = self.client.post(
                self.url, self.payload, content_type="application/json"
            )
            self.assertEqual(response.status_code, 400)
