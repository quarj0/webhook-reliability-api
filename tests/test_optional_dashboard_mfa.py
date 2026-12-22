import time
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import ControlToken
from apps.security.mfa import _totp, check_code, start_enrollment
from apps.security.mfa_api import issue_api_challenge
from apps.security.passwordless import verified_user


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class OptionalDashboardMFATests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = verified_user(email="owner@example.com", workspace_name="Workspace")

    def post(self, route, body, token=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return self.client.post(
            f"/control/v1/{route}", body, secure=True, content_type="application/json", **headers,
        )

    def skip(self):
        challenge = issue_api_challenge(self.user, login_method=ControlToken.LoginMethod.GOOGLE)
        response = self.post("auth/mfa/defer/", {"challenge": challenge})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.post("auth/mfa/defer/", {"challenge": challenge}).status_code, 400)
        return response.json()["token"]

    def test_skip_can_open_dashboard_but_cannot_issue_a_management_token(self):
        token = self.skip()
        session = ControlToken.objects.get(user=self.user)
        self.assertIsNone(session.mfa_verified_at)
        self.assertTrue(session.dashboard_without_mfa)
        self.assertEqual(session.login_method, ControlToken.LoginMethod.GOOGLE)
        response = self.client.get("/control/v1/me/", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.post("security/management-token/", {}, token).status_code, 403)

    def test_on_and_off_require_proof_and_revoke_previous_sessions(self):
        token = self.skip()
        start = self.post("security/authenticator/start/", {}, token)
        self.assertEqual(start.status_code, 200, start.content)
        challenge = start.json()["challenge"]
        setup = self.post("auth/mfa/enroll/", {"challenge": challenge})
        self.assertEqual(setup.status_code, 200, setup.content)
        code = _totp(setup.json()["secret"], int(time.time()) // 30)
        response = self.post("auth/mfa/complete/", {"challenge": challenge, "code": code})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.client.get(
            "/control/v1/me/", HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code, 401)
        verified = response.json()["token"]
        profile = self.client.get("/control/v2/me/", HTTP_AUTHORIZATION=f"Bearer {verified}")
        self.assertEqual(profile.json()["user"]["authentication_method"], "google")
        rejected = self.post("security/authenticator/disable/", {"code": "000000000"}, verified)
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(
            self.post("auth/mfa/defer/", {"challenge": issue_api_challenge(self.user)}).status_code,
            400,
        )
        recovery_code = response.json()["recovery_codes"][0]
        off = self.post("security/authenticator/disable/", {"code": recovery_code}, verified)
        self.assertEqual(off.status_code, 200, off.content)
        self.assertEqual(self.client.get(
            "/control/v1/me/", HTTP_AUTHORIZATION=f"Bearer {verified}",
        ).status_code, 401)
        status = self.client.get(
            "/control/v1/security/authenticator/",
            HTTP_AUTHORIZATION=f"Bearer {off.json()['token']}",
        )
        self.assertEqual(status.status_code, 200, status.content)
        self.assertFalse(status.json()["enabled"])
        new_token = off.json()["token"]
        profile = self.client.get("/control/v2/me/", HTTP_AUTHORIZATION=f"Bearer {new_token}")
        self.assertEqual(profile.json()["user"]["authentication_method"], "google")

    def test_settings_mfa_challenge_cannot_survive_initiating_session_logout(self):
        token = self.skip()
        start = self.post("security/authenticator/start/", {}, token)
        self.assertEqual(start.status_code, 200, start.content)
        self.assertFalse(start.json()["can_skip_enrollment"])
        challenge = start.json()["challenge"]
        self.assertEqual(self.post("auth/mfa/defer/", {"challenge": challenge}).status_code, 400)
        setup = self.post("auth/mfa/enroll/", {"challenge": challenge})
        self.assertEqual(setup.status_code, 200, setup.content)
        code = _totp(setup.json()["secret"], int(time.time()) // 30)
        self.assertEqual(self.post("auth/logout/", {}, token).status_code, 204)
        # A separate valid session for the same actor is not the originating
        # credential. A cached proof never resurrects a revoked session.
        _, another = ControlToken.issue(
            user=self.user, name="Dashboard session", dashboard_without_mfa=True,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.assertEqual(self.client.get(
            "/control/v2/me/", HTTP_AUTHORIZATION=f"Bearer {another}",
        ).status_code, 200)
        self.assertEqual(self.post("auth/mfa/complete/", {
            "challenge": challenge, "code": code,
        }, another).status_code, 400)
        self.assertFalse(ControlToken.objects.filter(
            user=self.user, mfa_verified_at__isnull=False,
        ).exists())
        self.assertEqual(self.post("auth/mfa/enroll/", {"challenge": challenge}).status_code, 400)

    def test_settings_mfa_challenge_cannot_survive_initiating_session_expiry(self):
        token = self.skip()
        start = self.post("security/authenticator/start/", {}, token)
        self.assertEqual(start.status_code, 200, start.content)
        ControlToken.objects.filter(user=self.user).update(expires_at=timezone.now())
        challenge = start.json()["challenge"]
        self.assertEqual(self.post("auth/mfa/enroll/", {"challenge": challenge}).status_code, 400)
        self.assertFalse(ControlToken.objects.filter(
            user=self.user, mfa_verified_at__isnull=False,
        ).exists())

    def test_malformed_control_authorization_is_denied(self):
        response = self.client.get("/control/v2/me/", HTTP_AUTHORIZATION=b"Bearer \xff")
        self.assertEqual(response.status_code, 401)

    def test_staff_cannot_skip(self):
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        response = self.post("auth/mfa/defer/", {"challenge": issue_api_challenge(self.user)})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ControlToken.objects.exists())

    def test_disable_rejects_further_guesses_after_five_attempts(self):
        _, secret = start_enrollment(self.user)
        check_code(self.user, _totp(secret, int(time.time()) // 30), enrolling=True)
        _, token = ControlToken.issue(
            user=self.user, name="Dashboard session", mfa_verified=True,
            expires_at=timezone.now() + timedelta(minutes=2),
        )
        route = "security/authenticator/disable/"
        for _ in range(5):
            self.assertEqual(self.post(route, {"code": "000000000"}, token).status_code, 400)
        self.assertEqual(self.post(route, {"code": "000000000"}, token).status_code, 429)
