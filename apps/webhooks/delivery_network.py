"""Distinguish a failed connection to Hookstride's proxy from receiver I/O."""

from contextlib import contextmanager

import httpx

from .delivery_failure import DeliveryDeadlineExceeded


class ProxyConnectionUnavailable(Exception):
    pass


@contextmanager
def stream_delivery(method, url, *, content, headers, timeout, follow_redirects, trust_env, proxy):
    proxy_connection_failed = False

    def trace(name, _info):
        nonlocal proxy_connection_failed
        # With an explicit proxy, this TCP connection is to the proxy. The
        # subsequent HTTPS CONNECT and receiver TLS handshake are separate.
        if name == "connection.connect_tcp.failed":
            proxy_connection_failed = True

    with httpx.Client(
        timeout=timeout, follow_redirects=follow_redirects, trust_env=trust_env, proxy=proxy,
    ) as client:
        try:
            with client.stream(
                method, url, content=content, headers=headers,
                extensions={"trace": trace} if proxy else None,
            ) as response:
                yield response
        except (httpx.ConnectError, httpx.ConnectTimeout, DeliveryDeadlineExceeded):
            if proxy_connection_failed:
                raise ProxyConnectionUnavailable from None
            raise
