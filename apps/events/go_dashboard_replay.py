"""Private Go replay bridge; never pass the dashboard service token to a browser."""

import json
from uuid import UUID

import httpx
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotFound,
    PermissionDenied,
    ValidationError,
)

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.go_dashboard_replay_key import replay_credential
from apps.controlplane.models import AccountMembership, ControlToken, WorkspaceAuditEvent
from apps.events.go_history import go_api_url
from apps.webhooks.models import Project

_client = httpx.Client(
    timeout=httpx.Timeout(8.0, connect=2.0), follow_redirects=False, trust_env=False,
)
_MAX_BYTES = 64 * 1024
MAX_GO_BATCH = 25


class ManualReplayInput(serializers.Serializer):
    request_id = serializers.UUIDField(required=True)


class GoReplayUnavailable(APIException):
    status_code = 503
    default_detail = (
        "Go manual replay is unavailable or could not be confirmed. Retry the same request ID."
    )


class GoReplayConflict(APIException):
    status_code = 409
    default_detail = "The delivery is not replayable."


class GoReplayQuota(APIException):
    status_code = 429
    default_detail = "The project allowance is exhausted or rate limited."


def locked_replay_project(request, project_id):
    project, member = get_project_membership(request.user, project_id)
    require_role(member, AccountMembership.Role.DEVELOPER)
    lock_workspace(project.account_id, require_active=True)
    project = get_object_or_404(
        Project.objects.select_for_update().select_related("account"),
        pk=project_id, account_id=project.account_id, is_active=True, account__is_active=True,
        environment=Project.Environment.PRODUCTION, django_admission_epoch__isnull=False,
    )
    member = get_object_or_404(
        AccountMembership.objects.select_for_update(),
        account_id=project.account_id, user=request.user, is_active=True,
    )
    require_role(member, AccountMembership.Role.DEVELOPER)
    # Hold the active user and token locks through the bounded private call.
    # Revoke/account deactivation/member role updates cannot race the bridge.
    token_id = getattr(request.auth, "pk", None)
    token = ControlToken.objects.select_for_update().select_related("user").filter(
        pk=token_id, user_id=request.user.pk,
    ).first()
    if token is None or not token.is_usable():
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    if token.login_method == ControlToken.LoginMethod.SAML:
        from apps.security.models import WorkspaceSAMLSession
        from apps.security.saml_scope import enforce_saml_scope

        session = WorkspaceSAMLSession.objects.select_for_update().select_related(
            "binding__configuration",
        ).filter(token=token).first()
        if session is None:
            raise AuthenticationFailed("Invalid or revoked workspace session.")
        enforce_saml_scope(request, token)
        if token.saml_account_id != project.account_id:
            raise PermissionDenied("This project is outside the workspace session.")
    # Re-evaluate the original authenticated session/MFA after the scope locks.
    verified = ControlPlaneTokenAuthentication().authenticate(request)
    if verified is None or verified[1].pk != token.pk:
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    return project


def reserve_selection(project, actor, request_id, event_ids, *, bulk):
    action = "project.go_bulk_replay_requested" if bulk else "project.go_manual_replay_requested"
    metadata = {"project_id": str(project.pk), "source_ids": sorted(map(str, event_ids))}
    prior = WorkspaceAuditEvent.objects.filter(
        account_id=project.account_id, actor=actor, action=action, subject=str(request_id),
    ).first()
    if prior is not None:
        if prior.metadata != metadata:
            raise ValidationError("This replay request ID was used for another selection.")
        return
    # Persist the selection even if the private request later returns an
    # uncertain receipt. Retrying exactly these IDs is safe; no fake queued
    # outcome is written, and Go remains authoritative for charges.
    WorkspaceAuditEvent.objects.create(
        account_id=project.account_id, actor=actor, action=action,
        subject=str(request_id), metadata=metadata,
    )


_PRIVATE_REPLAY_MARKER = "X-Hookstride-Private-Replay-V2"
_PRIVATE_REPLAY_PATHS = {
    "dashboard/replay-capability/": "capability/",
    "dashboard/replay/": "single/",
    "dashboard/bulk-replay/": "bulk/",
}


def _private_replay_url(path):
    if path not in _PRIVATE_REPLAY_PATHS:
        raise ValueError("Unknown replay operation")
    legacy = go_api_url(path)
    return (
        legacy.removesuffix("/api/v1/" + path)
        + "/internal/v2/dashboard-replay/" + _PRIVATE_REPLAY_PATHS[path]
    )


def _request(project, path, *, request_id=None, event_ids=None):
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        raise GoReplayUnavailable
    try:
        token, _ = replay_credential(project.pk, project.account_id, project.django_admission_epoch)
        headers = {
            "Authorization": "Bearer " + token,
            "X-Hookstride-Project": str(project.pk),
            "X-Hookstride-Workspace": str(project.account_id),
            "X-Hookstride-Handoff": str(project.django_admission_epoch),
        }
        if request_id is not None:
            headers["Idempotency-Key"] = str(UUID(str(request_id)))
        with _client.stream(
            "POST" if event_ids is not None else "GET", _private_replay_url(path),
            headers=headers,
            **({"json": {"event_ids": event_ids}} if event_ids is not None else {}),
        ) as response:
            # No automatic mutating fallback, even to a legacy private route.
            # An unmarked response could come from an old binary or proxy.
            # Do not advertise a capability until the canonical writer exists.
            if (
                response.headers.get("X-Hookstride-Data-Plane") != "go"
                or response.headers.get(_PRIVATE_REPLAY_MARKER) != "1"
            ):
                raise GoReplayUnavailable
            if response.status_code == 404 and event_ids is not None:
                raise NotFound("Event not found.")
            if response.status_code == 409:
                body = bytearray()
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > _MAX_BYTES:
                        raise GoReplayConflict
                    body.extend(chunk)
                try:
                    conflict = json.loads(body)
                except (ValueError, TypeError):
                    raise GoReplayConflict from None
                if (
                    isinstance(conflict, dict)
                    and conflict.get("code") == "STORED_PAYLOAD_UNAVAILABLE"
                ):
                    raise GoReplayConflict({
                        "code": "STORED_PAYLOAD_UNAVAILABLE",
                        "detail": "Stored payload exceeds the safe read budget.",
                    })
                raise GoReplayConflict
            if response.status_code == 429:
                raise GoReplayQuota
            if response.status_code == 400:
                raise ValidationError("The replay destination or selection is unavailable.")
            if response.status_code not in {200, 201}:
                raise GoReplayUnavailable
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > _MAX_BYTES:
                    raise GoReplayUnavailable
                body.extend(chunk)
            value = json.loads(body)
            if not isinstance(value, dict):
                raise GoReplayUnavailable
            return response.status_code, value
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError):
        raise GoReplayUnavailable from None


def capability(project):
    unavailable = {"manual_available": False, "available": False, "max_batch": MAX_GO_BATCH}
    try:
        status, row = _request(project, "dashboard/replay-capability/")
        if (
            status != 200 or row.get("project") != str(project.pk) or row.get("single") is not True
            or type(row.get("bulk")) is not bool or row.get("max_batch") != MAX_GO_BATCH
        ):
            return unavailable
    except APIException:
        return unavailable
    return {"manual_available": True, "available": row["bulk"], "max_batch": MAX_GO_BATCH}


def _receipt(item, source):
    if not isinstance(item, dict) or item.get("source_event_id") != source:
        raise GoReplayUnavailable
    code = item.get("status")
    if type(code) is not int or code not in {200, 201, 400, 401, 404, 409, 429, 503}:
        raise GoReplayUnavailable
    if code in {200, 201}:
        event_id = item.get("event_id")
        if not isinstance(event_id, str) or str(UUID(event_id)) != event_id or event_id == source:
            raise GoReplayUnavailable
        return {"source_id": source, "id": event_id, "status": code}
    detail = item.get("code")
    if detail not in {
        "UNAUTHORIZED", "EVENT_NOT_FOUND", "EVENT_NOT_REPLAYABLE", "EVENT_QUOTA_EXCEEDED",
        "IDEMPOTENCY_KEY_CONFLICT", "DESTINATION_UNAVAILABLE", "REPLAY_UNCONFIRMED",
        "STORED_PAYLOAD_UNAVAILABLE",
    } or item.get("event_id"):
        raise GoReplayUnavailable
    return {"source_id": source, "status": code, "code": detail}


def replay(project, event_id, request_id):
    source = str(UUID(str(event_id)))
    status, item = _request(project, "dashboard/replay/", request_id=request_id, event_ids=[source])
    try:
        receipt = _receipt(item, source)
        if receipt["status"] != status or status not in {200, 201}:
            raise GoReplayUnavailable
    except (ValueError, TypeError, KeyError):
        raise GoReplayUnavailable from None
    return status, receipt


def bulk_replay(project, event_ids, request_id):
    sources = [str(UUID(str(value))) for value in event_ids]
    if not 1 <= len(sources) <= MAX_GO_BATCH or len(set(sources)) != len(sources):
        raise ValidationError("Choose between 1 and 25 unique events.")
    status, value = _request(
        project, "dashboard/bulk-replay/", request_id=request_id, event_ids=sources,
    )
    items = value.get("results")
    if status != 200 or not isinstance(items, list) or len(items) != len(sources):
        raise GoReplayUnavailable
    try:
        results = [_receipt(item, source) for item, source in zip(items, sources, strict=True)]
    except (ValueError, TypeError, KeyError):
        raise GoReplayUnavailable from None
    accepted = [{"source_id": row["source_id"], "id": row["id"]} for row in results if "id" in row]
    return {"queued": len(accepted), "replays": accepted, "results": results}
