from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from apps.destinations.filtered_probe import probe_destination_url, seal_probe_url


@override_settings(WEBHOOK_EGRESS_PROXY="http://egress:3128")
class FilteredDestinationProbeTests(SimpleTestCase):
    @patch("apps.destinations.filtered_probe.httpx.Client")
    def test_https_head_uses_only_proxy_and_does_not_follow_redirect(self, client):
        result = MagicMock(status_code=302)
        connection = client.return_value.__enter__.return_value
        connection.stream.return_value.__enter__.return_value = result
        url = "https://receiver.example.com/webhook"
        self.assertEqual(
            probe_destination_url(seal_probe_url(url)),
            {"available": True, "reachable": False, "status": 302},
        )
        kwargs = client.call_args.kwargs
        self.assertEqual(kwargs["proxy"], "http://egress:3128")
        self.assertFalse(kwargs["trust_env"])
        self.assertFalse(kwargs["follow_redirects"])
        self.assertEqual(connection.stream.call_args.args, ("HEAD", url))
        self.assertNotIn("Authorization", connection.stream.call_args.kwargs["headers"])

    @patch("apps.destinations.filtered_probe.httpx.Client")
    def test_rejects_private_ip_http_custom_port_or_unsealed_url(self, client):
        for url in (
            "https://127.0.0.1/webhook",
            "http://receiver.example.com/webhook",
            "https://receiver.example.com:8443/webhook",
            "https://user:pass@receiver.example.com/webhook",
        ):
            self.assertEqual(probe_destination_url(seal_probe_url(url)), {"available": False})
        self.assertEqual(
            probe_destination_url("https://receiver.example.com"), {"available": False},
        )
        client.assert_not_called()

    @override_settings(WEBHOOK_EGRESS_PROXY="")
    @patch("apps.destinations.filtered_probe.httpx.Client")
    def test_no_proxy_means_no_network_io(self, client):
        self.assertEqual(
            probe_destination_url(seal_probe_url("https://receiver.example.com")),
            {"available": False},
        )
        client.assert_not_called()
