"""Opt-in local preview: outbound polling and numeric loopback-only HTTP delivery."""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime
from urllib.parse import unquote

import httpx

MAX_EVENT_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 400 * 1024


class ListenStopped(Exception):
    """A fixed, credential-free failure suitable for terminal output."""


class RetryPoll(Exception):
    pass


def local_url(port: int, path: str) -> str:
    decoded = unquote(path)
    if not 1 <= port <= 65535 or not re.fullmatch(r"/[A-Za-z0-9._~/%-]*", path):
        raise ListenStopped("Use a valid loopback port and an absolute HTTP path.")
    if (
        decoded.startswith("//")
        or ".." in decoded.split("/")
        or "\\" in decoded
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in decoded)
    ):
        raise ListenStopped("Use a plain local receiver path without traversal.")
    return f"http://127.0.0.1:{port}{path}"


def api_call(client, path, body, *, api_version, method="POST"):
    # All polling and acknowledgement calls use the same selected version.
    # Never send a management credential to another version or absolute URL.
    if api_version not in {"v1", "v2"} or not re.fullmatch(
        rf"/control/{api_version}/projects/[0-9a-f-]+/local-sessions/(?:[0-9a-f-]+/(?:poll/|revoke/|events/[0-9a-f-]+/ack/))?", path
    ):
        raise ListenStopped("Unsupported local forwarding API route.")
    try:
        with client.stream(method, path, json=body) as response:
            if response.status_code in (401, 403, 404):
                raise ListenStopped(
                    "Access ended, session expired, or local forwarding is not enabled."
                )
            if response.status_code in (409, 429) or response.status_code >= 500:
                raise RetryPoll()
            if response.status_code == 410:
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    raw.extend(chunk)
                    if len(raw) > 4096:
                        break
                try:
                    reason = json.loads(raw).get("reason")
                except (ValueError, AttributeError):
                    reason = None
                messages = {
                    "queue_full": "Local session stopped: preview queue is full. Use a faster receiver.",
                    "payload_too_large": "Local session stopped: event exceeds the local payload limit.",
                    "delivery_limit": "Local session stopped: delivery retry limit reached.",
                }
                raise ListenStopped(messages.get(reason, "Local session expired or revoked."))
            if not 200 <= response.status_code < 300:
                raise ListenStopped("Local forwarding API rejected the request.")
            raw = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ListenStopped("Forwarding response exceeds the safety limit.")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            return data
    except (httpx.HTTPError, httpx.InvalidURL):
        raise RetryPoll() from None
    except (ValueError, TypeError):
        raise ListenStopped("Invalid forwarding response.") from None


def checked_event(item, source_id):
    try:
        event = item["event"]
        event_id = str(uuid.UUID(event["id"]))
        if str(uuid.UUID(event["source_id"])) != source_id:
            raise ValueError
        if not isinstance(event["type"], str) or len(event["type"]) > 160:
            raise ValueError
        if not isinstance(event["data"], dict):
            raise ValueError
        body = json.dumps(event, ensure_ascii=True, separators=(",", ":")).encode()
        if len(body) > MAX_EVENT_BYTES:
            raise ListenStopped("Event exceeds the local payload limit.")
        attempt = item["attempt"]
        if type(attempt) is not int or not 1 <= attempt <= 20:
            raise ValueError
        return event_id, body, attempt
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ListenStopped("Invalid forwarding event.") from None


def _forwarding_api_client(origin, token):
    try:
        return httpx.Client(
            base_url=origin,
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
            timeout=25,
            follow_redirects=False,
        )
    except (httpx.HTTPError, httpx.InvalidURL, ImportError, ValueError):
        raise ListenStopped(
            "Unable to configure the Hookstride API connection. Check the URL and proxy settings."
        ) from None


def run_listener(*, origin, token, project_id, api_version, source_id, target, ttl, report, resume=None):
    """Keep credentials in memory. Never use local HTTP proxies or print bodies."""
    if api_version not in {"v1", "v2"}:
        raise ListenStopped("Unsupported local forwarding API version.")
    base = f"/control/{api_version}/projects/{project_id}/local-sessions/"
    session_id = None
    stopped = False
    with (
        _forwarding_api_client(origin, token) as api,
        httpx.Client(
            timeout=httpx.Timeout(5, connect=2), follow_redirects=False, trust_env=False
        ) as receiver,
    ):
        try:
            try:
                if resume:
                    active = api_call(api, base, None, api_version=api_version, method="GET").get("sessions", [])
                    if not isinstance(active, list) or any(not isinstance(i, dict) for i in active):
                        raise ListenStopped("Invalid session list response.")
                    created = next(
                        (
                            item
                            for item in active
                            if item.get("id") == resume and item.get("source_id") == source_id
                        ),
                        None,
                    )
                    if not created:
                        raise ListenStopped(
                            "Session is no longer active for this token and source."
                        )
                else:
                    created = api_call(api, base, {"source_id": source_id, "ttl_seconds": ttl}, api_version=api_version)
            except RetryPoll:
                raise ListenStopped(
                    "Could not start a session. Check API connectivity and try again."
                ) from None
            try:
                session_id = str(uuid.UUID(created["id"]))
                expires = datetime.fromisoformat(created["expires_at"].replace("Z", "+00:00"))
                if expires.tzinfo is None or expires <= datetime.now(UTC):
                    raise ValueError
            except (KeyError, TypeError, ValueError, AttributeError):
                raise ListenStopped("Invalid session response.") from None
            report(f"Connected · {target} · Ctrl+C to stop")
            report(f"Session · {session_id} · new verified events only")
            pending_ack = None
            failures = 0
            while datetime.now(UTC) < expires:
                try:
                    # A dropped ACK response must not cause a second local POST
                    # in this process. ACK is idempotent; repeat it before polling.
                    if pending_ack:
                        api_call(api, f"{base}{session_id}/events/{pending_ack}/ack/", {}, api_version=api_version)
                        report(f"Forwarded · {pending_ack}")
                        pending_ack = None
                    result = api_call(api, f"{base}{session_id}/poll/", {"wait_seconds": 0}, api_version=api_version)
                    events = result.get("events")
                    if not isinstance(events, list) or len(events) > 5:
                        raise ListenStopped("Invalid event batch.")
                    if failures:
                        report("Reconnected")
                    failures = 0
                    if not events:
                        time.sleep(2)  # Pace empty polls without holding API workers.
                        continue
                    for item in events:
                        if datetime.now(UTC) >= expires:
                            raise ListenStopped("Session expired. Start a new session to continue.")
                        event_id, body, attempt = checked_event(item, source_id)
                        report(f"Received · {event_id} · attempt {attempt}")
                        try:
                            with receiver.stream(
                                "POST",
                                target,
                                content=body,
                                headers={
                                    "Content-Type": "application/json",
                                    "X-Hookstride-Local-Event-Id": event_id,
                                    "X-Hookstride-Local-Session-Id": session_id,
                                },
                            ) as response:
                                code = response.status_code
                                # Never consume/print an untrusted receiver body.
                        except (httpx.HTTPError, httpx.InvalidURL):
                            report(
                                f"Receiver timeout or connection failure · {event_id} · will retry"
                            )
                            continue
                        if not 200 <= code < 300:
                            report(f"Receiver HTTP {code} · {event_id} · will retry")
                            continue
                        pending_ack = event_id
                        api_call(api, f"{base}{session_id}/events/{event_id}/ack/", {}, api_version=api_version)
                        report(f"Forwarded · {event_id}")
                        pending_ack = None
                except RetryPoll:
                    failures += 1
                    report("Connection interrupted · reconnecting")
                    time.sleep(min(2 ** min(failures, 4), 15))
            raise ListenStopped("Session expired. Start a new session to continue.")
        except KeyboardInterrupt:
            stopped = True
            report("Stopping")
        finally:
            if session_id:
                try:
                    api_call(api, f"{base}{session_id}/revoke/", {}, api_version=api_version)
                    report("Session revoked")
                except (RetryPoll, ListenStopped):
                    report("Revocation not confirmed · session will expire automatically")
            if stopped:
                report("Disconnected")
