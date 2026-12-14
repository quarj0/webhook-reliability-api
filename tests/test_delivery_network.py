import socket

import httpx
import pytest

from apps.webhooks.delivery_network import ProxyConnectionUnavailable, stream_delivery


def test_proxy_connection_error_is_local_but_direct_connection_error_is_ambiguous():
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
            pytest.raises(httpx.ConnectError),
            stream_delivery("POST", unavailable, proxy=None, **options),
        ):
            pytest.fail("The unavailable receiver unexpectedly accepted TCP")
