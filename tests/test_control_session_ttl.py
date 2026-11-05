"""Dashboard bearer tokens must respect the 12-hour browser session policy."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.base import _issue_control_token


class DashboardTokenExpirationTests(TestCase):
    @override_settings(CONTROL_TOKEN_TTL_HOURS=720)
    def test_month_long_configuration_cannot_extend_dashboard_session(self):
        user = get_user_model().objects.create_user(
            username="dashboard-session@example.com",
            email="dashboard-session@example.com",
        )
        before = timezone.now()
        token, raw = _issue_control_token(user, mfa_verified=True)
        self.assertTrue(raw.startswith("whrctl_"))
        self.assertGreaterEqual(token.expires_at, before + timedelta(hours=11))
        self.assertLessEqual(token.expires_at, before + timedelta(hours=12, seconds=5))

    @override_settings(CONTROL_TOKEN_TTL_HOURS=720)
    def test_explicitly_named_legacy_control_token_keeps_configured_expiry(self):
        user = get_user_model().objects.create_user(
            username="legacy-cli@example.com",
            email="legacy-cli@example.com",
        )
        before = timezone.now()
        token, _ = _issue_control_token(
            user, name="Dashboard generated token", mfa_verified=True
        )
        self.assertGreaterEqual(token.expires_at, before + timedelta(days=29))

    @override_settings(CONTROL_TOKEN_TTL_HOURS=2)
    def test_shorter_configured_expiration_still_applies(self):
        user = get_user_model().objects.create_user(
            username="short-session@example.com",
            email="short-session@example.com",
        )
        before = timezone.now()
        token, _ = _issue_control_token(user)
        self.assertGreaterEqual(token.expires_at, before + timedelta(hours=1, minutes=59))
        self.assertLessEqual(token.expires_at, before + timedelta(hours=2, seconds=5))
