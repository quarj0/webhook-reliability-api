"""Signed, project-scoped preview commands sent only to private Go ingress."""
import base64
import json
import time
from uuid import UUID

import httpx
from rest_framework.exceptions import APIException, NotFound

from apps.destinations.studio_trust import studio_signer
from apps.events.go_history import go_api_url, project_history_token

from .local_forwarding import BATCH_SIZE, MAX_ATTEMPTS, MAX_PAYLOAD_BYTES


class PreviewUnavailable(APIException):
    status_code = 503
    default_detail = "Could not confirm the Go listener. Check source publication and retry."


_client = httpx.Client(timeout=3, follow_redirects=False, trust_env=False)


def preview_command(project, session, action, message=None):
    from .forwarding_api import SessionLimit, SessionStopped

    try:
        body = json.dumps({
            "project": str(project.pk), "source": str(session.source_id),
            "session": str(session.pk), "issued": int(time.time()), "action": action,
            "expires": int(session.expires_at.timestamp()), "message": str(message or ""),
        }).encode()
        _, signer = studio_signer()
        signature = signer.sign(b"hookstride:local-preview:v1\x00" + body)
        headers = {
            "X-Preview-Signature": base64.urlsafe_b64encode(signature).decode().rstrip("="),
            "Authorization": "Bearer " + project_history_token(project),
            "X-Hookstride-Project": str(project.pk),
            "Content-Type": "application/json",
        }
        url = go_api_url("").removesuffix("/api/v1/") + "/internal/v2/local-preview/"
        with _client.stream("POST", url, headers=headers, content=body) as response:
            if response.headers.get("X-Hookstride-Data-Plane") != "go":
                raise PreviewUnavailable
            if response.status_code == 429:
                raise SessionLimit()
            if response.status_code == 404 and action == "ack":
                raise NotFound()
            if response.status_code not in {200, 410}:
                raise PreviewUnavailable
            raw = bytearray()
            for chunk in response.iter_bytes():
                raw.extend(chunk)
                if len(raw) > (MAX_PAYLOAD_BYTES + 128) * BATCH_SIZE:
                    raise PreviewUnavailable
            result = json.loads(raw)
            if response.status_code == 410:
                reason = result["reason"]
                if reason not in {"expired", "delivery_limit", "queue_full", "payload_too_large"}:
                    raise PreviewUnavailable
                raise SessionStopped({"detail": "Local session stopped.", "reason": reason})
        if action == "poll":
            items = result["events"]
            if not isinstance(items, list) or len(items) > BATCH_SIZE:
                raise PreviewUnavailable
            for item in items:
                event = item["event"]
                if (
                    set(item) != {"event", "attempt"}
                    or set(event) != {"id", "source_id", "received_at", "type", "data"}
                    or event["source_id"] != str(session.source_id)
                    or str(UUID(event["id"])) != event["id"]
                    or type(item["attempt"]) is not int or not 1 <= item["attempt"] <= MAX_ATTEMPTS
                    or not isinstance(event["data"], dict)
                    or not isinstance(event["received_at"], str)
                    or not isinstance(event["type"], str) or len(event["type"]) > 160
                ):
                    raise PreviewUnavailable
                if len(json.dumps(event, separators=(",", ":")).encode()) > MAX_PAYLOAD_BYTES:
                    raise SessionStopped(
                        {"detail": "Event too large.", "reason": "payload_too_large"}
                    )
            return {"events": items}
        key = {"start": "started", "ack": "acknowledged", "revoke": "revoked"}[action]
        if result[key] is not True:
            raise PreviewUnavailable
        return {key: True}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise PreviewUnavailable from None
