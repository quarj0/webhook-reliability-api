"""Public destination checks must remain safe with isolated Squid DNS."""

import socket
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from apps.webhooks.security import validate_public_webhook_url


class SquidDestinationChecks(SimpleTestCase):
    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_worker_uses_proxy_dns_but_still_checks_url_syntax(self, lookup):
        self.assertEqual(
            validate_public_webhook_url("https://example.com/hook", resolve_dns=False),
            "https://example.com/hook",
        )
        lookup.assert_not_called()
        with self.assertRaises(ValidationError):
            validate_public_webhook_url("ftp://example.com", resolve_dns=False)
        with self.assertRaises(ValidationError):
            validate_public_webhook_url(
                "https://user:password@example.com/", resolve_dns=False
            )

    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_worker_rejects_reserved_ipv4_ipv6_literals(self, lookup):
        for url in (
            "https://127.0.0.1/",
            "https://10.0.0.1/",
            "https://169.254.169.254/",
            "https://192.168.0.1/",
            "https://[::1]/",
            "https://[fc00::1]/",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_public_webhook_url(url, resolve_dns=False)
        lookup.assert_not_called()

    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_registration_keeps_dns_public_address_validation(self, lookup):
        lookup.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
        ]
        self.assertEqual(
            validate_public_webhook_url("https://example.com/hook"),
            "https://example.com/hook",
        )
        lookup.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        ]
        with self.assertRaises(ValidationError):
            validate_public_webhook_url("https://example.com/hook")

    @override_settings(
        WEBHOOK_EGRESS_PROXY="http://egress-proxy:3128",
        WEBHOOK_EGRESS_LEGACY_DESTINATIONS=False,
    )
    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_proxied_destinations_require_https_and_standard_port(self, lookup):
        for url in (
            "http://example.com/",
            "http://example.com:80/hook",
            "https://example.com:8443/hook",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_public_webhook_url(url, resolve_dns=False)
        self.assertEqual(
            validate_public_webhook_url(
                "https://example.com:443/hook", resolve_dns=False
            ),
            "https://example.com:443/hook",
        )
        lookup.assert_not_called()

    @override_settings(
        WEBHOOK_EGRESS_PROXY="http://egress-proxy:3128",
        WEBHOOK_EGRESS_LEGACY_DESTINATIONS=True,
    )
    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_legacy_public_http_and_custom_port_receivers_remain_valid(self, lookup):
        for url in (
            "http://example.com/legacy",
            "http://example.com:8080/receiver",
            "https://example.com:8443/receiver",
            "https://example.com:443/receiver",
        ):
            with self.subTest(url=url):
                self.assertEqual(
                    validate_public_webhook_url(url, resolve_dns=False), url
                )
        for url in (
            "http://127.0.0.1/",
            "http://169.254.169.254/",
            "https://10.0.0.5:8443/",
            "http://[::1]:8080/",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_public_webhook_url(url, resolve_dns=False)
        lookup.assert_not_called()

    def test_production_egress_proxy_preserves_public_legacy_ports(self):
        from pathlib import Path

        path = (
            Path(__file__).resolve().parents[1]
            / "deploy/egress/squid.production.conf"
        )
        config = path.read_text()
        self.assertIn("acl TLS_ports port 443 1024-65535", config)
        self.assertIn("acl HTTP_ports port 80 1024-65535", config)
        self.assertIn("http_access deny !CONNECT !webhook_post", config)
        self.assertIn("http_access deny CONNECT !TLS_ports", config)
        self.assertIn("http_access deny blocked_dest", config)
        self.assertIn("http_access deny blocked_names", config)
        self.assertIn("http_access deny !hookstride_worker", config)
