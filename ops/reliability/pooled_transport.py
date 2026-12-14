"""Thread-safe keepalive transport for controlled capacity tests.

Uses the execution environment's proxy/CA settings. Redirects are refused,
responses are bounded and no credentials or response text are logged.
"""

from contextlib import contextmanager
from io import BytesIO
from urllib.error import HTTPError, URLError

import httpx


class PooledOpener:
    def __init__(self, *, transport=None):
        self.client = httpx.Client(
            transport=transport,
            follow_redirects=False,
            trust_env=True,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=100),
        )

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.client.close()

    @contextmanager
    def open(self, request, timeout=10):
        try:
            with self.client.stream(
                request.get_method(),
                request.full_url,
                content=request.data,
                headers=dict(request.header_items()),
                timeout=timeout,
            ) as response:
                wrapper = BoundedResponse(response)
                if response.status_code >= 400:
                    raise HTTPError(
                        request.full_url,
                        response.status_code,
                        "HTTP rejection",
                        response.headers,
                        BytesIO(wrapper.read(2048)),
                    )
                yield wrapper
        except httpx.HTTPError as exc:
            raise URLError(type(exc).__name__) from exc


class BoundedResponse:
    def __init__(self, response):
        self.response = response
        self.status = response.status_code
        self.headers = response.headers

    def read(self, size):
        result = bytearray()
        for chunk in self.response.iter_bytes():
            result.extend(chunk[: max(0, size - len(result))])
            if len(result) >= size:
                break
        return bytes(result)
