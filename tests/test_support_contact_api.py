"""Public support API stays usable from the API-only backend."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings


@override_settings(
    RESEND_API_KEY="test-resend-key",
    AUTH_EMAIL_FROM="Hookstride <noreply@example.com>",
    HOOKSTRIDE_SUPPORT_EMAIL="support@example.com",
)
class SupportContactAPITests(TestCase):
    path = "/control/v1/support/contact/"

    def setUp(self):
        cache.clear()
        self.payload = {
            "name": "Example User",
            "email": "user@example.com",
            "topic": "account",
            "message": "I have lost both my authenticator and my recovery codes.",
            "website": "",
        }

    @patch("apps.security.support_api._mail")
    def test_sends_recovery_request_without_login(self, mail):
        response = self.client.post(
            self.path, self.payload, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(mail.call_count, 1)
        self.assertEqual(mail.call_args.args[0], "support@example.com")
        self.assertIn("user@example.com", mail.call_args.args[2])

    @patch("apps.security.support_api._mail")
    def test_repeated_submission_is_rate_limited(self, mail):
        self.assertEqual(
            self.client.post(
                self.path, self.payload, content_type="application/json"
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                self.path, self.payload, content_type="application/json"
            ).status_code,
            429,
        )
        self.assertEqual(mail.call_count, 1)

    @patch("apps.security.support_api._mail")
    def test_invalid_payload_is_rejected(self, mail):
        data = dict(self.payload, message="short")
        response = self.client.post(self.path, data, content_type="application/json")
        self.assertEqual(response.status_code, 400)
        mail.assert_not_called()

    @override_settings(HOOKSTRIDE_SUPPORT_EMAIL="")
    def test_missing_support_mailbox_returns_503(self):
        response = self.client.post(
            self.path, self.payload, content_type="application/json"
        )
        self.assertEqual(response.status_code, 503)
