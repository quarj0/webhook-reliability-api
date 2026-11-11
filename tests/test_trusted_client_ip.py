from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.security.client_ip import TrustedClientIPMiddleware


class TrustedClientIPTests(SimpleTestCase):
    def resolve(self, peer, header, networks):
        with override_settings(TRUSTED_PROXY_CIDRS=networks):
            request = RequestFactory().get(
                "/", REMOTE_ADDR=peer, HTTP_X_FORWARDED_FOR=header, HTTP_CF_CONNECTING_IP="1.1.1.1"
            )
            TrustedClientIPMiddleware(lambda request: HttpResponse())(request)
            return request.META["REMOTE_ADDR"]

    def test_direct_call_cannot_forge_a_forwarded_identity(self):
        self.assertEqual(self.resolve("8.8.8.8", "1.1.1.1", []), "8.8.8.8")
        self.assertEqual(self.resolve("8.8.8.8", "1.1.1.1", ["10.0.0.2/32"]), "8.8.8.8")

    def test_walks_right_to_left_only_through_verified_proxy_hops(self):
        trusted = ["10.0.0.2/32", "192.0.2.0/24"]
        self.assertEqual(self.resolve("10.0.0.2", "8.8.8.8,192.0.2.3", trusted), "8.8.8.8")
        # Forged left prefix cannot override the actual untrusted hop.
        self.assertEqual(self.resolve("10.0.0.2", "1.1.1.1,8.8.8.8", trusted), "8.8.8.8")
        self.assertEqual(self.resolve("10.0.0.2", "invalid,8.8.8.8", trusted), "8.8.8.8")
        self.assertEqual(
            self.resolve("10.0.0.2", "2001:4860:4860::8888", trusted), "2001:4860:4860::8888"
        )

    def test_malformed_oversized_or_ambiguous_chain_keeps_peer(self):
        for header in (
            "invalid",
            "",
            "8.8.8.8,",
            "8.8.8.8:123",
            "fe80::1%eth0",
            ",".join(["8.8.8.8"] * 17),
            "a" * 1025,
        ):
            with self.subTest(header=header[:20]):
                self.assertEqual(self.resolve("10.0.0.2", header, ["10.0.0.2/32"]), "10.0.0.2")
        with (
            override_settings(TRUSTED_PROXY_CIDRS=["invalid"]),
            self.assertRaises(ImproperlyConfigured),
        ):
            TrustedClientIPMiddleware(lambda request: HttpResponse())
