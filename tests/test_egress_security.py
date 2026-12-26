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


    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_special_use_internal_and_ambiguous_literals_always_refused(self, lookup):
        for url in (
            "https://224.0.0.1/", "https://240.0.0.1/", "https://192.88.99.1/",
            "https://100.64.0.1/", "https://198.18.0.1/", "https://[ff02::1]/",
            "https://[64:ff9b::7f00:1]/", "https://[::ffff:10.0.0.1]/",
            "https://[fe80::1%25eth0]/", "https://database/", "https://sub.home.arpa/",
            "https://LOCALHOST./", "https://metadata.internal/", "https://127.1/",
            "https://0x7f.0.0.1/", "https://@example.com/", "https://example.com:0/",
            "https://" + "0" * 63 + ".1/",
            "https://0x" + "0" * 61 + ".1/",
            "https://0X7F.0.0.1/",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                validate_public_webhook_url(url, resolve_dns=False)
        lookup.assert_not_called()

    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_mixed_public_and_blocked_dns_not_admitted(self, lookup):
        lookup.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("ff02::1", 443, 0, 0)),
        ]
        with self.assertRaises(ValidationError):
            validate_public_webhook_url("https://example.com/hook")
        lookup.return_value = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:10.0.0.1", 443, 0, 0)),
        ]
        with self.assertRaises(ValidationError):
            validate_public_webhook_url("https://example.com/hook")
        lookup.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 443, 0, 0)),
        ]
        self.assertEqual(
            validate_public_webhook_url("https://example.com/"), "https://example.com/"
        )

    def test_proxy_explicit_prefix_policy_matches_validator(self):
        import re
        from pathlib import Path

        from apps.webhooks.security import BLOCKED_DESTINATION_PREFIXES

        root = Path(__file__).resolve().parents[1]
        prefixes = {str(network) for network in BLOCKED_DESTINATION_PREFIXES}
        for name in ("squid.conf", "squid.production.conf", "squid.staging.conf"):
            config = (root / "deploy/egress" / name).read_text()
            self.assertEqual(
                set(re.findall(r"^acl blocked_dest dst (\S+)$", config, re.M)), prefixes
            )
        go = (root / "dataplane/destination_probe.go").read_text()
        self.assertEqual(set(re.findall(r'netip.MustParsePrefix\("([^"]+)"\)', go)), prefixes)


    @patch("apps.webhooks.security.socket.getaddrinfo")
    def test_old_registration_dns_is_not_a_delivery_authority(self, lookup):
        lookup.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
        ]
        url = "https://stale-registered.example/hook"
        self.assertEqual(validate_public_webhook_url(url), url)
        lookup.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))
        ]
        # A fresh registration rejects the changed answer; a proxied worker
        # cannot use its own potentially stale DNS to authorize connection.
        with self.assertRaises(ValidationError):
            validate_public_webhook_url(url)
        lookup.reset_mock()
        self.assertEqual(validate_public_webhook_url(url, resolve_dns=False), url)
        lookup.assert_not_called()
