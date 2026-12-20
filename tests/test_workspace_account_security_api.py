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
                "can_enable": False,
                "can_disable": False,
                "can_rotate": False,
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

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_management_history_shows_only_masked_identifiers_and_metadata(
        self, _has_mfa, mfa_filter,
    ):
        mfa_filter.return_value.exists.return_value = True
        legacy, legacy_raw = _issue_control_token(
            self.user, name="Management API access", mfa_verified=True,
        )
        response = self.client.post(
            "/control/v1/security/management-token/",
            {"label": "GitHub Actions QA", "expires_days": 7},
            content_type="application/json",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(response.status_code, 201, response.content)
        raw = response.json()["token"]
        credential = response.json()["credential"]
        self.assertEqual(credential["name"], "GitHub Actions QA")
        self.assertEqual(credential["status"], "active")
        self.assertEqual(credential["masked_token"], ControlToken.objects.get(
            pk=credential["id"],
        ).masked_token)
        self.assertNotEqual(credential["masked_token"], raw)
        self.assertNotIn(raw, str(credential))
        self.assertEqual(response["Cache-Control"], "no-store")

        history = self.client.get(
            "/control/v1/security/management-tokens/",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(history.status_code, 200, history.content)
        self.assertEqual(history["Cache-Control"], "private, no-store")
        data = history.json()
        self.assertFalse(data["has_more"])
        self.assertEqual(len(data["tokens"]), 2)
        self.assertEqual({x["id"] for x in data["tokens"]},
                         {credential["id"], str(legacy.pk)})
        self.assertEqual({x["name"] for x in data["tokens"]},
                         {"GitHub Actions QA", "Unlabelled management token"})
        for secret in (raw, legacy_raw, self.verified_raw):
            self.assertNotIn(secret, history.content.decode())
        for token in data["tokens"]:
            self.assertNotIn("token_hash", token)
            self.assertNotIn("signing_secret", token)
            self.assertIn("last_used_at", token)
            self.assertIn("expires_at", token)

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_management_token_can_be_revoked_and_history_remains(
        self, _has_mfa, mfa_filter,
    ):
        mfa_filter.return_value.exists.return_value = True
        issued = self.client.post(
            "/control/v1/security/management-token/",
            {"label": "QA runner"},
            content_type="application/json",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(issued.status_code, 201, issued.content)
        raw = issued.json()["token"]
        token_id = issued.json()["credential"]["id"]
        path = f"/control/v1/security/management-tokens/{token_id}/revoke/"
        revoked = self.client.post(
            path, {}, content_type="application/json",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(revoked.status_code, 200, revoked.content)
        self.assertEqual(revoked.json()["credential"]["status"], "revoked")
        self.assertEqual(self.client.post(
            path, {}, content_type="application/json",
            **self.auth(self.verified_raw),
        ).status_code, 200)
        self.assertFalse(ControlToken.objects.get(pk=token_id).is_usable())
        self.assertEqual(self.client.get(
            "/control/v1/me/", **self.auth(raw),
        ).status_code, 401)
        history = self.client.get(
            "/control/v1/security/management-tokens/", **self.auth(self.verified_raw),
        )
        self.assertEqual(history.json()["tokens"][0]["status"], "revoked")

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_management_token_management_is_user_scoped_and_mfa_gated(
        self, _has_mfa, mfa_filter,
    ):
        mfa_filter.return_value.exists.return_value = True
        other = verified_user(
            email="not-this-user@example.com",
            workspace_name="Other Workspace",
        )
        foreign, _ = _issue_control_token(
            other, name="Management API access", mfa_verified=True,
        )
        history = self.client.get(
            "/control/v1/security/management-tokens/", **self.auth(self.verified_raw),
        )
        self.assertEqual(history.status_code, 200)
        self.assertNotIn(str(foreign.pk), str(history.json()))
        path = f"/control/v1/security/management-tokens/{foreign.pk}/revoke/"
        self.assertEqual(self.client.post(
            path, {}, content_type="application/json",
            **self.auth(self.verified_raw),
        ).status_code, 404)
        foreign.refresh_from_db()
        self.assertTrue(foreign.is_active)
        self.assertEqual(self.client.get(
            "/control/v1/security/management-tokens/",
            **self.auth(self.unverified_raw),
        ).status_code, 401)

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_management_token_label_and_expiry_validation(
        self, _has_mfa, mfa_filter,
    ):
        mfa_filter.return_value.exists.return_value = True
        for payload in (
            {"label": "Hidden\nHeader"},
            {"label": "a" * 81},
            {"expires_days": 0},
            {"expires_days": 366},
        ):
            response = self.client.post(
                "/control/v1/security/management-token/",
                payload, content_type="application/json",
                **self.auth(self.verified_raw),
            )
            self.assertEqual(response.status_code, 400, response.content)

    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    @patch("apps.security.account_security_api.has_mfa", return_value=True)
    def test_management_token_pagination_keeps_old_credentials_revocable(
        self, _has_mfa, mfa_filter,
    ):
        mfa_filter.return_value.exists.return_value = True
        ids = []
        for i in range(102):
            token, _ = _issue_control_token(
                self.user, name=f"Management API access · App {i}", mfa_verified=True,
            )
            ids.append(str(token.pk))
        path = "/control/v1/security/management-tokens/"
        first = self.client.get(
            path, {"page": 1, "page_size": 100}, **self.auth(self.verified_raw),
        )
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(len(first.json()["tokens"]), 100)
        self.assertTrue(first.json()["has_more"])
        self.assertEqual(first.json()["next_page"], 2)
        second = self.client.get(
            path, {"page": 2, "page_size": 100}, **self.auth(self.verified_raw),
        )
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(len(second.json()["tokens"]), 2)
        self.assertIsNone(second.json()["next_page"])
        found = {row["id"] for row in first.json()["tokens"] + second.json()["tokens"]}
        self.assertEqual(found, set(ids))
        oldest = ids[0]
        revoke = self.client.post(
            f"{path}{oldest}/revoke/", {}, content_type="application/json",
            **self.auth(self.verified_raw),
        )
        self.assertEqual(revoke.status_code, 200, revoke.content)
        self.assertEqual(revoke.json()["credential"]["status"], "revoked")
        for query in ({"page": 0}, {"page": -1}, {"page_size": 101}, {"page": "bad"}):
            invalid = self.client.get(path, query, **self.auth(self.verified_raw))
            self.assertEqual(invalid.status_code, 400, invalid.content)


    @patch("apps.security.account_security_api.authenticator_optional")
    @patch("apps.security.account_security_api.has_mfa")
    @patch("apps.controlplane.authentication.UserMFA.objects.filter")
    def test_dashboard_status_matches_authenticated_mfa_actions(self, auth_mfa, has_mfa, optional):
        path = "/control/v2/security/authenticator/"
        for enabled, verified, permitted, expected in (
            (False, False, True, (True, False, False)),
            (True, False, True, (False, False, False)),
            (True, True, False, (False, False, True)),
            (True, True, True, (False, True, True)),
        ):
            has_mfa.return_value = enabled
            optional.return_value = permitted
            auth_mfa.return_value.exists.return_value = enabled
            _, raw = _issue_control_token(
                self.user, name="Dashboard session", mfa_verified=verified,
            )
            response = self.client.get(path, **self.auth(raw))
            if response.status_code == 401:
                # Mandatory authenticator policy can reject a session entirely;
                # an unauthorized request must never provide capability flags.
                self.assertFalse(verified)
                self.assertNotIn("can_enable", response.json())
                continue
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Cache-Control"], "no-store")
            payload = response.json()
            self.assertEqual(
                tuple(payload[key] for key in ("can_enable", "can_disable", "can_rotate")),
                expected,
            )
            self.assertNotIn("recovery_codes", payload)
