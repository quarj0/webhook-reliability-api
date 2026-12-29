"""Regular issuer metadata is proof-bound, never a client-supplied privilege."""

import re
import time
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory

from apps.controlplane.models import AccountMembership, ControlToken, OAuthIdentity
from apps.security.control_api_views import LoginView
from apps.security.mfa import _totp
from apps.security.passwordless import digest
from apps.webhooks.models import Account, Project

AUTH = "/control/v2/auth/"


@override_settings(
    GOOGLE_OAUTH_CLIENT_ID="issuer-fixture",
    GOOGLE_OAUTH_CLIENT_SECRET="issuer-fixture-only",
)
class RegularAuthIssuerTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="issuer@example.test",
            email="issuer@example.test",
            password="fixture-password",
        )
        self.account = Account.objects.create(name="Issuer", slug="issuer-fixture")
        Project.objects.create(account=self.account, name="Production", slug="production")
        self.member = AccountMembership.objects.create(
            user=self.user,
            account=self.account,
            role=AccountMembership.Role.OWNER,
        )

    def email_challenge(self):
        with patch("apps.controlplane.passwordless._mail") as sent:
            response = self.client.post(
                AUTH + "email/start/",
                {"email": self.user.email},
                format="json",
                secure=True,
            )
        self.assertEqual(response.status_code, 200)
        code = re.search(r"code is ([0-9]{8})\b", sent.call_args.args[2]).group(1)
        result = self.client.post(
            AUTH + "email/verify/",
            {
                "challenge": response.data["challenge"],
                "code": code,
            },
            format="json",
            secure=True,
            HTTP_X_HOOKSTRIDE_MFA_FLOW="next",
        )
        self.assertEqual(result.status_code, 202)
        return result.data["challenge"]

    def enroll_and_complete(self, challenge):
        enrolled = self.client.post(
            AUTH + "mfa/enroll/",
            {
                "challenge": challenge,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(enrolled.status_code, 200, enrolled.data)
        code = _totp(enrolled.data["secret"], int(time.time()) // 30)
        return self.client.post(
            AUTH + "mfa/complete/",
            {
                "challenge": challenge,
                "code": code,
                "login_method": "saml",
            },
            format="json",
            secure=True,
        )

    def test_email_mfa_records_actual_server_verified_method_not_spoofed_request(self):
        challenge = self.email_challenge()
        self.assertTrue(challenge.startswith("mfa-primary."))
        self.assertIsNone(cache.get("control:mfa-api:" + digest("control-mfa:" + challenge)))
        result = self.enroll_and_complete(challenge)
        self.assertEqual(result.status_code, 200, result.data)
        token = ControlToken.objects.get(user=self.user)
        self.assertTrue(token.matches(result.data["token"]))
        self.assertEqual(token.name, "Dashboard session")
        self.assertEqual(token.login_method, ControlToken.LoginMethod.EMAIL_CODE)
        self.assertIsNotNone(token.mfa_verified_at)

    @patch("apps.security.google_api.verify_id_token")
    def test_google_mfa_records_verified_google_subject_method(self, verify):
        verify.return_value = {
            "sub": "issuer-fixture-google-sub",
            "email": "google-issuer@example.test",
            "name": "Fixture Google",
        }
        response = self.client.post(
            AUTH + "google/verify/",
            {
                "id_token": "x" * 150,
                "nonce": "a" * 44,
                "signup": True,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(response.status_code, 202, response.data)
        result = self.enroll_and_complete(response.data["challenge"])
        self.assertEqual(result.status_code, 200, result.data)
        token = ControlToken.objects.get(user__email="google-issuer@example.test")
        self.assertTrue(token.matches(result.data["token"]))
        self.assertEqual(token.login_method, ControlToken.LoginMethod.GOOGLE)
        self.assertIsNotNone(token.mfa_verified_at)

    def test_legacy_password_issuer_metadata_is_not_an_mfa_grant_or_new_route(self):
        # The existing legacy view has no new public route; this exercises its
        # internal issuance contract without enabling password endpoints.
        response = LoginView.as_view()(
            APIRequestFactory().post(
                "/fixture-password-issuer/",
                {
                    "email": self.user.email,
                    "password": "fixture-password",
                },
                format="json",
                secure=True,
            )
        )
        self.assertEqual(response.status_code, 200, response.data)
        token = ControlToken.objects.get(user=self.user)
        self.assertEqual(token.login_method, ControlToken.LoginMethod.PASSWORD)
        self.assertIsNone(token.mfa_verified_at)
        for name, method in (
            ("Management API access", ControlToken.LoginMethod.GOOGLE),
            ("CLI browser session", ControlToken.LoginMethod.PASSWORD),
            ("Dashboard session", ControlToken.LoginMethod.SAML),
        ):
            issued, _ = ControlToken.issue(
                user=self.user,
                name=name,
                mfa_verified=True,
                login_method=method,
                expires_at=timezone.now() + timedelta(hours=1),
            )
            self.assertIsNone(issued.login_method)

    def test_settings_enrollment_proof_cannot_replace_revoked_browser_session(self):
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        session, raw = ControlToken.issue(
            user=self.user,
            name="Dashboard session",
            login_method=ControlToken.LoginMethod.EMAIL_CODE,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        info = self.client.post(
            "/control/v2/security/authenticator/start/", {}, format="json", secure=True
        )
        self.assertEqual(info.status_code, 200, info.data)
        challenge = info.data["challenge"]
        self.client.credentials()
        enrolled = self.client.post(
            AUTH + "mfa/enroll/", {"challenge": challenge}, format="json", secure=True
        )
        self.assertEqual(enrolled.status_code, 200, enrolled.data)
        session.revoke()
        code = _totp(enrolled.data["secret"], int(time.time()) // 30)
        denied = self.client.post(
            AUTH + "mfa/complete/",
            {
                "challenge": challenge,
                "code": code,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(denied.status_code, 400)
        self.assertFalse(
            ControlToken.objects.filter(user=self.user, mfa_verified_at__isnull=False).exists()
        )

    def test_primary_proof_rejected_after_identity_generation_change(self):
        challenge = self.email_challenge()
        self.user.set_password("new-fixture-password")
        self.user.save(update_fields=["password"])
        denied = self.client.post(
            AUTH + "mfa/enroll/",
            {
                "challenge": challenge,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(denied.status_code, 400)
        self.assertFalse(ControlToken.objects.filter(user=self.user).exists())

    def test_dormant_device_and_saml_credentials_still_denied_while_legacy_access_works(self):
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        legacy, raw = ControlToken.issue(
            user=self.user,
            name="Management API access",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.assertEqual(legacy.purpose, "")
        self.assertIsNone(legacy.login_method)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(self.client.get("/control/v2/me/").status_code, 200)
        for fields in (
            {"purpose": "cli_device"},
            {"login_method": ControlToken.LoginMethod.SAML},
        ):
            token, raw = ControlToken.issue(
                user=self.user,
                name="Dashboard session",
                mfa_verified=True,
                expires_at=timezone.now() + timedelta(hours=1),
            )
            ControlToken.objects.filter(pk=token.pk).update(**fields)
            self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
            self.assertEqual(self.client.get("/control/v2/me/").status_code, 401)

    def test_settings_enrollment_keeps_exact_regular_method_and_no_client_override(self):
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        session, raw = ControlToken.issue(
            user=self.user,
            name="Dashboard session",
            login_method=ControlToken.LoginMethod.GOOGLE,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        info = self.client.post(
            "/control/v2/security/authenticator/start/", {}, format="json", secure=True
        )
        self.assertEqual(info.status_code, 200, info.data)
        self.client.credentials()
        completed = self.enroll_and_complete(info.data["challenge"])
        self.assertEqual(completed.status_code, 200, completed.data)
        session.refresh_from_db()
        self.assertFalse(session.is_active)
        fresh = ControlToken.objects.get(user=self.user, is_active=True)
        self.assertEqual(fresh.purpose, "")
        self.assertEqual(fresh.login_method, ControlToken.LoginMethod.GOOGLE)
        self.assertIsNotNone(fresh.mfa_verified_at)
        self.assertTrue(fresh.matches(completed.data["token"]))

    @patch("apps.security.google_api.verify_id_token")
    def test_google_primary_mfa_rejects_rebound_or_deleted_provider_identity(self, verify):
        verify.return_value = {
            "sub": "issuer-google-binding",
            "email": self.user.email,
            "name": "Fixture",
        }
        for change in ("rebound", "deleted"):
            OAuthIdentity.objects.create(
                provider="google", subject="issuer-google-binding", user=self.user,
            )
            response = self.client.post(
                AUTH + "google/verify/",
                {"id_token": "x" * 150, "nonce": "a" * 44},
                format="json", secure=True,
            )
            self.assertEqual(response.status_code, 202, response.data)
            challenge = response.data["challenge"]
            enrolled = self.client.post(
                AUTH + "mfa/enroll/", {"challenge": challenge},
                format="json", secure=True,
            )
            self.assertEqual(enrolled.status_code, 200, enrolled.data)
            binding = OAuthIdentity.objects.get(provider="google", subject="issuer-google-binding")
            if change == "rebound":
                binding.subject = "other-subject"
                binding.save(update_fields=["subject"])
            else:
                binding.delete()
            denied = self.client.post(
                AUTH + "mfa/complete/",
                {"challenge": challenge,
                 "code": _totp(enrolled.data["secret"], int(time.time()) // 30)},
                format="json", secure=True,
            )
            self.assertEqual(denied.status_code, 400, denied.data)
            self.assertFalse(ControlToken.objects.filter(user=self.user).exists())
            OAuthIdentity.objects.filter(user=self.user).delete()

    @override_settings(DASHBOARD_OPTIONAL_MFA=True)
    def test_mfa_disable_invalidates_pre_enrollment_and_confirmed_primary_proofs(self):
        stale_unenrolled = self.email_challenge()
        cache.delete(f"auth:email:{digest(self.user.email)}")
        result = self.enroll_and_complete(self.email_challenge())
        self.assertEqual(result.status_code, 200, result.data)
        cache.delete(f"auth:email:{digest(self.user.email)}")
        stale_confirmed = self.email_challenge()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {result.data['token']}")
        disabled = self.client.post(
            "/control/v2/security/authenticator/disable/",
            {"code": result.data["recovery_codes"][0]}, format="json", secure=True,
        )
        self.assertEqual(disabled.status_code, 200, disabled.data)
        self.client.credentials()
        for stale in (stale_unenrolled, stale_confirmed):
            denied = self.client.post(
                AUTH + "mfa/enroll/", {"challenge": stale}, format="json", secure=True,
            )
            self.assertEqual(denied.status_code, 400, denied.data)
        # A genuine fresh sign-in can still complete the existing deferred
        # customer flow; the security change does not revoke the replacement session.
        self.assertTrue(ControlToken.objects.filter(user=self.user, is_active=True).exists())

    @override_settings(DASHBOARD_OPTIONAL_MFA=True)
    def test_mfa_disable_fails_closed_if_generation_rotation_is_not_persisted(self):
        result = self.enroll_and_complete(self.email_challenge())
        self.assertEqual(result.status_code, 200, result.data)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {result.data['token']}")
        real_set = cache.set

        def lose_generation(key, *args, **kwargs):
            if key.startswith("control:mfa-generation:"):
                return None
            return real_set(key, *args, **kwargs)

        with patch("apps.security.mfa_api.cache.set", side_effect=lose_generation):
            denied = self.client.post(
                "/control/v2/security/authenticator/disable/",
                {"code": result.data["recovery_codes"][0]}, format="json", secure=True,
            )
        self.assertEqual(denied.status_code, 400, denied.data)
        self.assertTrue(ControlToken.objects.filter(user=self.user, is_active=True).exists())
        from apps.security.mfa import has_mfa
        self.assertTrue(has_mfa(self.user))
