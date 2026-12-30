import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from apps.webhooks.delivery_network import ProxyConnectionUnavailable, stream_delivery


def test_proxy_connection_error_and_missing_proxy_fail_closed():
    with socket.socket() as listener:
        # Keep a loopback port reserved without listening. No external request is made.
        listener.bind(("127.0.0.1", 0))
        unavailable = f"http://127.0.0.1:{listener.getsockname()[1]}"
        options = {
            "content": b"", "headers": {}, "timeout": 1,
            "follow_redirects": False, "trust_env": False,
        }
        with (
            pytest.raises(ProxyConnectionUnavailable),
            stream_delivery("POST", "https://receiver.invalid/", proxy=unavailable, **options),
        ):
            pytest.fail("The unavailable proxy unexpectedly accepted TCP")

        with (
            pytest.raises(ProxyConnectionUnavailable),
            stream_delivery("POST", unavailable, proxy=None, **options),
        ):
            pytest.fail("Missing proxy allowed direct receiver access")

def test_delivery_rejects_proxy_bypass_flags_and_unsafe_configuration():
    options = {
        "content": b"", "headers": {}, "timeout": 1,
        "follow_redirects": False, "trust_env": False,
    }
    for proxy, overrides in (
        ("http://127.0.0.1:3128", {"follow_redirects": True}),
        ("http://127.0.0.1:3128", {"trust_env": True}),
        ("ftp://127.0.0.1:3128", {}),
        ("http://secret:password@127.0.0.1:3128", {}),
        ("http://127.0.0.1:3128/?secret=x", {}),
        ("http://127.0.0.1:0", {}),
    ):
        with (
            pytest.raises(ProxyConnectionUnavailable),
            stream_delivery("POST", "https://example.com/", proxy=proxy, **(options | overrides)),
        ):
            pytest.fail("Unsafe proxy configuration was accepted")


def test_actual_proxy_denial_and_redirect_do_not_fallback():
    requests = []

    class Proxy(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            requests.append(("CONNECT", self.path))
            self.send_response(403)
            self.end_headers()

        def do_POST(self):
            requests.append(("POST", self.path))
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/private")
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as proxy:
        thread = Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{proxy.server_port}"
            options = {
                "content": b"", "headers": {}, "timeout": 2,
                "follow_redirects": False, "trust_env": False, "proxy": origin,
            }
            # A public-looking hostname can resolve privately at dispatch;
            # the filtering proxy must be the final authority, never fallback.
            with (
                pytest.raises(httpx.ProxyError),
                stream_delivery("POST", "https://stale-registered.example/hook", **options),
            ):
                pytest.fail("Filtering proxy denial was bypassed")
            with stream_delivery("POST", "http://example.com/hook", **options) as response:
                assert response.status_code == 302
            assert requests == [
                ("CONNECT", "stale-registered.example:443"),
                ("POST", "http://example.com/hook"),
            ]
        finally:
            proxy.shutdown()
            thread.join(timeout=3)
