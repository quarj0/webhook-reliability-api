"""MFA challenge isolation, enrollment, recovery and legacy API compatibility."""

import re
import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.security.mfa import _totp
from apps.webhooks.models import Account, Project


class NextMFATests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="owner-next@example.com", email="owner-next@example.com"
        )
        account = Account.objects.create(name="MFA", slug="next-mfa")
        Project.objects.create(account=account, name="Prod", slug="prod")
        AccountMembership.objects.create(
            account=account, user=self.user, role=AccountMembership.Role.OWNER
        )

    def verified_email(self, *, mfa_flow=True):
        with patch("apps.controlplane.passwordless._mail") as sent:
            response = self.client.post(
                "/control/v1/auth/email/start/",
                {"email": self.user.email},
                format="json",
                secure=True,
            )
        self.assertEqual(response.status_code, 200, response.data)
        code = re.search(r"code is ([0-9]{8})\b", sent.call_args.args[2]).group(1)
        headers = {"HTTP_X_HOOKSTRIDE_MFA_FLOW": "next"} if mfa_flow else {}
        return self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": response.data["challenge"], "code": code},
            format="json",
            secure=True,
            **headers,
        )

    def test_owner_can_enroll_then_use_mfa_verified_control_token(self):
        response = self.verified_email()
        self.assertEqual(response.status_code, 202, response.data)
        self.assertTrue(response.data["requires_mfa"])
        self.assertTrue(response.data["enrollment_required"])
        challenge = response.data["challenge"]
        self.assertEqual(self.client.get("/control/v1/me/").status_code, 401)
        start = self.client.post(
            "/control/v1/auth/mfa/enroll/",
            {"challenge": challenge},
            format="json",
            secure=True,
        )
        self.assertEqual(start.status_code, 200, start.data)
        self.assertIn("otpauth://", start.data["uri"])
        code = _totp(start.data["secret"], int(time.time()) // 30)
        completed = self.client.post(
            "/control/v1/auth/mfa/complete/",
            {"challenge": challenge, "code": code},
            format="json",
            secure=True,
        )
        self.assertEqual(completed.status_code, 200, completed.data)
        new_token = completed.json()["token"]
        profile = self.client.get("/control/v2/me/", HTTP_AUTHORIZATION=f"Bearer {new_token}")
        self.assertEqual(profile.json()["user"]["authentication_method"], "email_code")
        self.assertEqual(len(completed.data["recovery_codes"]), 10)
        raw = completed.data["token"]
        token = ControlToken.objects.get(user=self.user)
        self.assertIsNotNone(token.mfa_verified_at)
        self.assertTrue(token.matches(raw))
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(self.client.get("/control/v1/me/").status_code, 200)
        self.client.credentials()
        self.assertEqual(
            self.client.post(
                "/control/v1/auth/mfa/complete/",
                {"challenge": challenge, "code": code},
                format="json",
                secure=True,
            ).status_code,
            400,
        )

        cache.clear()
        # Existing MFA users must verify an authenticator/recovery code again.
        second = self.verified_email()
        self.assertEqual(second.status_code, 202, second.data)
        self.assertFalse(second.data["enrollment_required"])
        self.assertEqual(
            self.client.post(
                "/control/v1/auth/mfa/enroll/",
                {"challenge": second.data["challenge"]},
                format="json",
                secure=True,
            ).status_code,
            400,
        )
        verified = self.client.post(
            "/control/v1/auth/mfa/complete/",
            {
                "challenge": second.data["challenge"],
                "code": completed.data["recovery_codes"][0],
            },
            format="json",
            secure=True,
        )
        self.assertEqual(verified.status_code, 200, verified.data)
        self.assertNotIn("recovery_codes", verified.data)

    def test_wrong_code_cannot_issue_control_token(self):
        response = self.verified_email()
        challenge = response.data["challenge"]
        for _ in range(5):
            result = self.client.post(
                "/control/v1/auth/mfa/complete/",
                {"challenge": challenge, "code": "000000"},
                format="json",
                secure=True,
            )
            self.assertEqual(result.status_code, 400, result.data)
        self.assertEqual(ControlToken.objects.filter(user=self.user).count(), 0)
        exhausted = self.client.post(
            "/control/v1/auth/mfa/complete/",
            {"challenge": challenge, "code": "000000"},
            format="json",
            secure=True,
        )
        self.assertEqual(exhausted.status_code, 400)

    def test_existing_control_api_403_contract_is_preserved(self):
        response = self.verified_email(mfa_flow=False)
        self.assertEqual(response.status_code, 403, response.data)
        self.assertNotIn("challenge", response.data)

    def test_challenge_requires_https_and_is_tenant_unaware(self):
        response = self.verified_email()
        challenge = response.data["challenge"]
        self.assertEqual(
            self.client.post(
                "/control/v1/auth/mfa/enroll/",
                {"challenge": challenge},
                format="json",
                secure=False,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/control/v1/auth/mfa/enroll/",
                {"challenge": "not-a-valid-challenge"},
                format="json",
                secure=True,
            ).status_code,
            400,
        )
