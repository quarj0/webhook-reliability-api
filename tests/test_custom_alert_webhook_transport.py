"""Isolated assertions for the dormant custom-alert HTTP transport."""
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx

from apps.alerts import custom_webhook_transport as transport

TARGET = "https://receiver.example.test/hook"
PROXY = "http://egress.example.test:3128"


class CustomWebhookTransportTests(TestCase):
    def test_requires_explicit_proxy(self):
        with patch.object(transport.httpx, "AsyncClient") as client:
            with self.assertRaisesRegex(RuntimeError, "^notification_proxy_required$"):
                transport.post_notification(TARGET, body=b"{}", headers={}, proxy="")
            client.assert_not_called()

    def test_sync_uses_explicit_proxy_and_never_follows_redirects(self):
        @contextmanager
        def stream(*_args, **_kwargs):
            yield SimpleNamespace(status_code=307)

        with (
            patch.object(transport.monkey, "is_module_patched", return_value=True),
            patch.object(transport.httpx, "stream", side_effect=stream) as request,
        ):
            self.assertEqual(transport.post_notification(
                TARGET, body=b"{}", headers={}, proxy=PROXY,
            ), 307)
        request.assert_called_once_with(
            "POST", TARGET, content=b"{}", headers={}, proxy=PROXY,
            follow_redirects=False, trust_env=False, timeout=5,
        )

    def test_async_uses_explicit_proxy_and_never_follows_redirects(self):
        @asynccontextmanager
        async def client(*_args, **_kwargs):
            @asynccontextmanager
            async def stream(*_args, **_kwargs):
                yield SimpleNamespace(status_code=307)
            yield SimpleNamespace(stream=stream)

        with (
            patch.object(transport.monkey, "is_module_patched", return_value=False),
            patch.object(transport.httpx, "AsyncClient", side_effect=client) as request,
        ):
            self.assertEqual(transport.post_notification(
                TARGET, body=b"{}", headers={}, proxy=PROXY,
            ), 307)
        request.assert_called_once_with(
            proxy=PROXY, follow_redirects=False, trust_env=False, timeout=5,
        )

    def test_request_exceptions_do_not_disclose_receiver(self):
        with (
            patch.object(transport.monkey, "is_module_patched", return_value=True),
            patch.object(transport.httpx, "stream", side_effect=httpx.ConnectError(TARGET)),
            self.assertRaisesRegex(RuntimeError, "^notification_transport_failed$") as caught,
        ):
            transport.post_notification(TARGET, body=b"{}", headers={}, proxy=PROXY)
        self.assertTrue(caught.exception.__suppress_context__)
