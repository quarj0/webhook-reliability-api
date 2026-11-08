"""Regression tests for audited, MFA-gated recovery-code rotation."""

import json
import time
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import ControlToken, WorkspaceAuditEvent
from apps.security.mfa import _totp, check_code, rotate_recovery_codes, start_enrollment
from apps.security.passwordless import verified_user


@override_settings(
    DEBUG=True, SECRET_KEY="test-security-key-with-sufficient-length-for-rotation-tests"
)
class MFARecoveryRotationTests(TestCase):
    def setUp(self):
        self.user = verified_user(
            email="rotate@example.com", workspace_name="Recovery Test"
        )
        _, secret = start_enrollment(self.user)
        self.previous = check_code(
            self.user, _totp(secret, int(time.time()) // 30), enrolling=True
        )
        _, self.verified_token = ControlToken.issue(
            user=self.user,
            name="Verified browser session",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.path = "/control/v1/security/authenticator/recovery-codes/rotate/"

    def test_rotates_codes_and_revokes_entire_previous_set(self):
        response = self.client.post(
            self.path,
            json.dumps({"code": self.previous[0]}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.verified_token}",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        new = response.json()["recovery_codes"]
        self.assertEqual(len(new), 10)
        self.assertEqual(len(set(new)), 10)
        self.assertFalse(set(new).intersection(self.previous))
        for old in self.previous:
            with self.assertRaises(ValidationError):
                check_code(self.user, old)
        self.assertTrue(check_code(self.user, new[0]))
        self.assertTrue(
            WorkspaceAuditEvent.objects.filter(
                actor=self.user, action="mfa.recovery_codes_rotated"
            ).exists()
        )

    def test_rejects_invalid_factor_without_rotating(self):
        response = self.client.post(
            self.path,
            json.dumps({"code": "incorrect-factor"}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.verified_token}",
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(check_code(self.user, self.previous[1]))

    def test_rejects_without_authenticated_mfa_session(self):
        response = self.client.post(
            self.path,
            json.dumps({"code": self.previous[0]}),
            content_type="application/json",
        )
        self.assertIn(response.status_code, (401, 403))
        self.assertTrue(check_code(self.user, self.previous[1]))

    def test_old_recovery_code_cannot_rotate_twice(self):
        rotate_recovery_codes(self.user, self.previous[0])
        with self.assertRaises(ValidationError):
            rotate_recovery_codes(self.user, self.previous[0])
