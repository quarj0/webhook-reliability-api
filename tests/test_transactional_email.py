"""Rendered transactional emails use compatible HTML and plain-text fallbacks."""

import re
from unittest.mock import patch

import httpx
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings

from apps.security.passwordless import _mail, issue_code


@override_settings(
    RESEND_API_KEY="resend-test-key",
    AUTH_EMAIL_FROM="Hookstride <noreply@example.com>",
)
class EmailTemplateTests(SimpleTestCase):
    @patch("apps.security.passwordless.httpx.post")
    def test_resend_receives_both_html_and_text(self, post):
        html = render_to_string("emails/verification.html", {"code": "WKQ6678V"})
        _mail("recipient@example.com", "Verify", "Your code is WKQ6678V", html=html)

        post.assert_called_once()
        request = post.call_args.kwargs
        self.assertEqual(request["json"]["text"], "Your code is WKQ6678V")
        self.assertEqual(request["json"]["html"], html)
        self.assertIn("WKQ6678V", html)
        self.assertIn("10 minutes", html)
        self.assertIn("https://hookstride.com/email-mark.png", html)
        self.assertIn("Never share verification codes", html)
        self.assertNotIn("WKQ6678V", request["headers"]["Authorization"])

    @patch("apps.security.passwordless.httpx.post")
    def test_plain_text_emails_remain_supported(self, post):
        _mail("support@example.com", "Support", "Contact request")
        self.assertEqual(post.call_args.kwargs["json"]["text"], "Contact request")
        self.assertNotIn("html", post.call_args.kwargs["json"])

    def test_invitation_template_escapes_workspace_content(self):
        link = "https://hookstride.com/app/invitations/accept/?token=abc123"
        html = render_to_string(
            "emails/invitation.html",
            {
                "workspace_name": "<script>alert(1)</script> & Team",
                "role": "developer",
                "invitation_url": link,
            },
        )
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("Accept invitation", html)
        self.assertIn("7 days", html)
        self.assertIn(link, html)

    @patch("apps.security.passwordless.httpx.post")
    def test_resend_failure_does_not_include_message_in_error(self, post):
        from rest_framework.exceptions import ValidationError

        post.side_effect = httpx.TimeoutException("timeout")
        with self.assertRaises(ValidationError) as exc:
            _mail(
                "recipient@example.com",
                "Verify",
                "Your code is SECRET123",
                html="<p>SECRET123</p>",
            )
        self.assertNotIn("SECRET123", str(exc.exception))


@override_settings(
    DEBUG=True,
    RESEND_API_KEY="resend-test-key",
    AUTH_EMAIL_FROM="Hookstride <noreply@example.com>",
)
class VerificationEmailDeliveryTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("apps.security.passwordless.httpx.post")
    def test_issued_code_appears_in_both_email_versions(self, post):
        with patch("apps.security.passwordless.secrets.choice", side_effect="01023456"):
            challenge = issue_code(email="someone@example.com", workspace_name="Example")
        self.assertIsNotNone(challenge.pk)
        payload = post.call_args.kwargs["json"]
        match = re.search(r"code is ([0-9]{8})\b", payload["text"])
        self.assertIsNotNone(match)
        code = match.group(1)
        self.assertEqual(code, "01023456")
        self.assertIn(code, payload["html"])
        self.assertEqual(payload["subject"], "Your Hookstride verification code")
        self.assertNotIn(challenge.code_digest, payload["html"])
