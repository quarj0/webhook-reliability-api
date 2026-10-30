import socket
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.webhooks.security import validate_public_webhook_url


class DestinationValidationTests(SimpleTestCase):
    def test_bad_port_is_validation_error_not_server_exception(self):
        with self.assertRaisesRegex(ValidationError, "invalid port"):
            validate_public_webhook_url("https://example.com:bad/webhooks")

    def test_fragment_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, "fragment"):
            validate_public_webhook_url("https://example.com/webhook#secret")

    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_mixed_public_private_dns_records_rejected(self, resolve):
        resolve.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443)),
        ]
        with self.assertRaisesRegex(ValidationError, "public IP addresses"):
            validate_public_webhook_url("https://example.com/webhook")

    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_global_dns_records_accepted(self, resolve):
        resolve.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        ]
        url = "https://example.com/webhook"
        self.assertEqual(validate_public_webhook_url(url), url)
        resolve.assert_called_once_with("example.com", 443)
