"""Regression tests for authenticated workspace security endpoints."""

from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import ControlToken
from apps.security.passwordless import verified_user


@override_settings(DEBUG=True)
class WorkspaceAccountSecurityTests(TestCase):
    def setUp(self):
        self.user = verified_user(
            email="workspace-security@example.com",
            workspace_name="Security Workspace",
        )
        _, self.unverified_raw = _issue_control_token(
            self.user, name="Email-only session", mfa_verified=False
        )
        _, self.verified_raw = _issue_control_token(
            self.user, name="MFA session", mfa_verified=True
        )

    def auth(self, raw):
        return {"HTTP_AUTHORIZATION": "Bearer " + raw}

    @patch("apps.security.account_security_api.has_mfa", return_value=False)
    def test_authenticator_status_does_not_expose_recovery_secrets(self, _has_mfa):
        response = self.client.get(
            "/control/v1/security/authenticator/",
            **self.auth(self.unverified_raw),
        )
        # Privileged workspace owners are blocked by the existing token guard.
        self.assertEqual(response.status_code, 401)

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_status_is_read_only_with_verified_auth(self, _has_mfa, mfa_filter):
        mfa_filter.return_value.exists.return_value = True
        response = self.client.get(
            "/control/v1/security/authenticator/",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "enabled": True,
                "email": self.user.email,
            },
        )
        self.assertNotIn("recovery_codes", response.json())

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_email_only_token_cannot_issue_management_token(self, _has_mfa, mfa_filter):
        mfa_filter.return_value.exists.return_value = True
        before = ControlToken.objects.count()
        response = self.client.post(
            "/control/v1/security/management-token/",
            {},
            content_type="application/json",
            **self.auth(self.unverified_raw),
        )
        self.assertIn(response.status_code, [401, 403])
        self.assertNotIn("token", response.json())
        self.assertEqual(ControlToken.objects.count(), before)

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_verified_session_issues_one_time_management_token(
        self, _has_mfa, mfa_filter
    ):
        mfa_filter.return_value.exists.return_value = True
        response = self.client.post(
            "/control/v1/security/management-token/",
            {},
            content_type="application/json",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response["Cache-Control"], "no-store")
        raw = response.json()["token"]
        issued = ControlToken.objects.get(prefix=raw.split("_")[1])
        self.assertTrue(issued.matches(raw))
        self.assertIsNotNone(issued.mfa_verified_at)

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=False)
    def test_no_active_mfa_cannot_issue_even_with_flagged_token(
        self, _has_mfa, mfa_filter
    ):
        mfa_filter.return_value.exists.return_value = True
        response = self.client.post(
            "/control/v1/security/management-token/",
            {},
            content_type="application/json",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("token", response.json())
