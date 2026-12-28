"""Private signed versioned control bridge; never falls back after a request."""

import json
from datetime import datetime
from uuid import UUID, uuid4

import httpx
from django.conf import settings
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.billing.models import CustomWorkspacePeriod, EventPlanFreePeriod, EventPlanPurchase
from apps.events import go_dashboard_replay
from apps.events.versioned_control_command import CONTRACT, prepare_command

_client = httpx.Client(
    timeout=httpx.Timeout(12.0, connect=2.0), follow_redirects=False, trust_env=False,
)
_PATH = "/internal/v2/dashboard-control/"
_MARKER = "X-Hookstride-Versioned-Control-V1"


def has_source_history(workspace_id):
    """Pending payment alone leaves the existing legacy admission intact."""
    return (
        EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).exists()
        or EventPlanPurchase.objects.filter(
            workspace_id=workspace_id, activated_at__isnull=False,
        ).exists()
        or CustomWorkspacePeriod.objects.filter(
            workspace_id=workspace_id, starts_at__isnull=False,
        ).exists()
    )


def _require_uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value or UUID(value).int == 0:
        raise ValueError("Invalid receipt identity")
    return value


def _request(request, project_id, **selection):
    # The reviewed private origin is not derived from browser input, public
    # API origin, provider data or redirects. This service is unpublished.
    if settings.GO_STUDIO_PRIVATE_ORIGIN != "http://hookstride-go-dashboard:8092":
        raise go_dashboard_replay.GoReplayUnavailable
    body, key_id, proof = prepare_command(request, project_id, **selection)
    command = json.loads(body)
    try:
        with _client.stream(
            "POST", settings.GO_STUDIO_PRIVATE_ORIGIN + _PATH,
            headers={
                "X-Hookstride-Control-Key": key_id,
                "X-Hookstride-Control-Proof": proof,
                "Content-Type": "application/json",
            },
            content=body,
        ) as response:
            if (
                response.headers.get("X-Hookstride-Data-Plane") != "go"
                or response.headers.get(_MARKER) != "1"
            ):
                raise go_dashboard_replay.GoReplayUnavailable
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > 64 * 1024:
                    raise go_dashboard_replay.GoReplayUnavailable
                data.extend(chunk)
            receipt = json.loads(data)
            if not isinstance(receipt, dict):
                raise go_dashboard_replay.GoReplayUnavailable
            if response.status_code == 401:
                raise PermissionDenied("Current dashboard session authority is unavailable.")
            if response.status_code == 404:
                raise NotFound("Event or destination not found.")
            if response.status_code == 409:
                raise go_dashboard_replay.GoReplayConflict
            if response.status_code == 429:
                raise go_dashboard_replay.GoReplayQuota
            if response.status_code == 400:
                raise ValidationError("The requested operation is unavailable.")
            if response.status_code not in {200, 201, 202}:
                raise go_dashboard_replay.GoReplayUnavailable
            return response.status_code, receipt, command
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError):
        raise go_dashboard_replay.GoReplayUnavailable from None


def _validate_scope(receipt, command):
    return (
        receipt.get("contract") == CONTRACT
        and receipt.get("project") == command["project"]
        and receipt.get("workspace") == command["workspace"]
        and receipt.get("handoff") == command["handoff"]
        and receipt.get("target") == command["target"]
        and receipt.get("manifest") == command["manifest"]
        and receipt.get("request_id") == command["request_id"]
        and type(receipt.get("generation")) is int
        and receipt["generation"] == command["generation"]
    )


def studio(request, project_id, destination_id, *, studio, request_id, event_type, payload_json):
    selection = {
        "action": "studio" if studio else "quick",
        "request_id": request_id, "destination_id": destination_id,
    }
    if studio:
        selection.update(event_type=event_type, payload_json=payload_json)
    status, receipt, command = _request(request, project_id, **selection)
    try:
        state = receipt.get("status")
        deadline = receipt.get("credit_hold_expires_at")
        if (
            not _validate_scope(receipt, command)
            or receipt.get("destination") != command["destination"]
            or receipt.get("request_id") != command["request_id"]
            or receipt.get("event_type") != command["event_type"]
            or state not in {"pending", "delivering", "delivered", "failed",
                             "held_for_credits", "expired_for_credits"}
            or (status == 202 and state != "held_for_credits")
            or (status == 201 and state != "pending")
            or (status != 200 and state == "expired_for_credits")
        ):
            raise ValueError("Invalid Studio receipt")
        event_id = _require_uuid(receipt.get("id"))
        if state in {"held_for_credits", "expired_for_credits"}:
            if not isinstance(deadline, str):
                raise ValueError("Missing hold deadline")
            parsed = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("Missing hold timezone")
        elif deadline is not None:
            raise ValueError("Unexpected hold deadline")
    except (ValueError, TypeError, KeyError):
        raise go_dashboard_replay.GoReplayUnavailable from None
    result = {
        "id": event_id, "project": command["project"], "destination": command["destination"],
        "request_id": command["request_id"], "status": state,
    }
    if deadline is not None:
        result["credit_hold_expires_at"] = deadline
    return result


def capability(request, project_id):
    unavailable = {"manual_available": False, "available": False, "max_batch": 25}
    try:
        status, receipt, command = _request(
            request, project_id, action="replay_capability", request_id=uuid4(),
        )
        if (
            status != 200 or not _validate_scope(receipt, command)
            or receipt.get("single") is not True or type(receipt.get("bulk")) is not bool
            or receipt.get("max_batch") != 25
        ):
            return unavailable
    except (go_dashboard_replay.GoReplayUnavailable, PermissionDenied, NotFound):
        return unavailable
    return {"manual_available": True, "available": receipt["bulk"], "max_batch": 25}


def replay(request, project_id, event_id, request_id):
    source = str(UUID(str(event_id)))
    status, value, command = _request(
        request, project_id, action="replay", request_id=request_id, source_event_id=source,
    )
    try:
        if not _validate_scope(value, command):
            raise ValueError("Invalid replay scope")
        receipt = go_dashboard_replay._receipt(value.get("result"), source)
        if receipt["status"] != status or status not in {200, 201}:
            raise ValueError("Invalid replay receipt")
    except (ValueError, TypeError, KeyError):
        raise go_dashboard_replay.GoReplayUnavailable from None
    return status, receipt


def bulk_replay(request, project_id, ids, request_id):
    sources = [str(UUID(str(value))) for value in ids]
    if not 1 <= len(sources) <= 25 or len(set(sources)) != len(sources):
        raise ValidationError("Choose between 1 and 25 unique events.")
    status, value, command = _request(
        request, project_id, action="bulk_replay", request_id=request_id, source_event_ids=sources,
    )
    items = value.get("results")
    if (
        status != 200 or not _validate_scope(value,command)
        or not isinstance(items, list) or len(items) != len(sources)
    ):
        raise go_dashboard_replay.GoReplayUnavailable
    try:
        results = [
            go_dashboard_replay._receipt(item, source)
            for item, source in zip(items, sources, strict=True)
        ]
    except (ValueError, TypeError, KeyError):
        raise go_dashboard_replay.GoReplayUnavailable from None
    accepted = [{"source_id": row["source_id"], "id": row["id"]} for row in results if "id" in row]
    return {"queued": len(accepted), "replays": accepted, "results": results}
