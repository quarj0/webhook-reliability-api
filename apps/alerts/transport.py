"""Bound receiver I/O by a wall-clock deadline in both worker pool modes."""
import asyncio
from datetime import timedelta
from uuid import UUID

import httpx
from gevent import Timeout, monkey

REQUEST_DEADLINE_SECONDS = 20
SOCKET_TIMEOUT_SECONDS = 5
# Resend keys deduplicate for 24h. Bound retries conservatively by the
# reservation creation time, which cannot be later than the first send.
EMAIL_RETRY_MAX_AGE = timedelta(hours=23)


async def _async_post(url, *, body, headers, proxy, deadline):
    # Cancellation interrupts incomplete response headers, not only body reads.
    async with asyncio.timeout(deadline):
        async with httpx.AsyncClient(
            proxy=proxy, follow_redirects=False, trust_env=False,
            timeout=SOCKET_TIMEOUT_SECONDS,
        ) as client:
            async with client.stream("POST", url, content=body, headers=headers) as response:
                return response.status_code


def post_notification(url, *, body, headers, proxy, deadline=REQUEST_DEADLINE_SECONDS):
    """No detached threads or surviving requests after a timeout.

    Production Celery uses a monkey-patched gevent pool. Use its greenlet
    timer there; in unpatched synchronous workers use cancellable async I/O.
    """
    try:
        if monkey.is_module_patched("socket"):
            if not monkey.is_module_patched("ssl"):
                raise RuntimeError("notification_transport_not_cooperative")
            with (
                Timeout(deadline, RuntimeError("notification_deadline_exceeded")),
                httpx.stream(
                    "POST", url, content=body, headers=headers, proxy=proxy,
                    follow_redirects=False, trust_env=False, timeout=SOCKET_TIMEOUT_SECONDS,
                ) as response,
            ):
                return response.status_code
        return asyncio.run(_async_post(
            url, body=body, headers=headers, proxy=proxy, deadline=deadline,
        ))
    except (TimeoutError, httpx.HTTPError):
        raise RuntimeError("notification_transport_failed") from None

def require_email_acceptance(response):
    """Resend 2xx without a trackable email receipt is not acceptance evidence."""
    response.raise_for_status()
    try:
        if len(response.content) > 4096:
            raise ValueError
        value = response.json()
        if not isinstance(value, dict) or UUID(value.get("id", "")).int == 0:
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise RuntimeError("notification_receipt_unconfirmed") from None
