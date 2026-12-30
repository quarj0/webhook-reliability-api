"""Distinguish a failed connection to Hookstride's proxy from receiver I/O."""

from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx

from .delivery_failure import DeliveryDeadlineExceeded


class ProxyConnectionUnavailable(Exception):
    pass


@contextmanager
def stream_delivery(method, url, *, content, headers, timeout, follow_redirects, trust_env, proxy):
    # Runtime dispatch must never downgrade to direct receiver DNS or
    # environment proxies, even if a deployment configuration is incomplete.
    try:
        configured = urlsplit(proxy or "")
        if (configured.scheme not in {"http", "https"} or not configured.hostname
                or configured.username is not None or configured.password is not None
                or configured.path not in ("", "/") or configured.query or configured.fragment
                or configured.port == 0 or follow_redirects or trust_env):
            raise ValueError
    except (ValueError, TypeError):
        raise ProxyConnectionUnavailable from None
    proxy_connection_failed = False

    def trace(name, _info):
        nonlocal proxy_connection_failed
        # With an explicit proxy, this TCP connection is to the proxy. The
        # subsequent HTTPS CONNECT and receiver TLS handshake are separate.
        if name == "connection.connect_tcp.failed":
            proxy_connection_failed = True

    with httpx.Client(
        timeout=timeout, follow_redirects=False, trust_env=False, proxy=proxy,
    ) as client:
        try:
            with client.stream(
                method, url, content=content, headers=headers,
                extensions={"trace": trace},
            ) as response:
                yield response
        except (httpx.ConnectError, httpx.ConnectTimeout, DeliveryDeadlineExceeded):
            if proxy_connection_failed:
                raise ProxyConnectionUnavailable from None
            raise
