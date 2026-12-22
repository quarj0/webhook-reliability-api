"""Authenticated, non-delivering preview of a user-supplied synthetic event."""
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import httpx
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.billing.workspace_entitlements import require_plan_feature
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.destinations.capabilities import go_destination_payload_available
from apps.destinations.private_tools_v2 import (
    canonical_destination_tool_response,
    private_destination_tools_url,
)
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.go_history import project_history_token, uses_go_history
from apps.ingress.delivery_contracts import render_body, validate_field_map
from apps.webhooks.payloads import encode_json_payload, validate_event_type

PREVIEW_REQUEST_BYTES = 24 * 1024
PREVIEW_PAYLOAD_BYTES = 16 * 1024
PREVIEW_OUTPUT_BYTES = 64 * 1024
PREVIEW_ID = UUID("00000000-0000-4000-8000-000000000001")
PREVIEW_TIME = datetime(2026, 1, 1, tzinfo=UTC)
_GO_PREVIEW_CLIENT = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)


class GoPreviewUnavailable(APIException):
    status_code = 503
    default_detail = "Go delivery preview is temporarily unavailable."


def _go_preview_request(sample, raw_request):
    """Retain sample precision while using the same map values as a Django save."""
    source = raw_request.decode("utf-8")
    decoder = json.JSONDecoder(parse_float=str)

    def skip_space(index):
        while index < len(source) and source[index] in " \t\r\n":
            index += 1
        return index

    # The JSON parser has already validated the complete object. Track the
    # last value for a duplicate key, matching both JSON decoders.
    offset = skip_space(skip_space(0) + 1)
    raw_payload = None
    while offset < len(source) and source[offset] != "}":
        key, end_key = decoder.raw_decode(source, offset)
        start = skip_space(skip_space(end_key) + 1)
        _, end_value = decoder.raw_decode(source, start)
        if key == "payload":
            raw_payload = source[start:end_value]
        offset = skip_space(end_value)
        if offset >= len(source) or source[offset] != ",":
            break
        offset = skip_space(offset + 1)
    if raw_payload is None:
        raise ValueError("Sample payload is missing.")
    options = {key: value for key, value in sample.items() if key != "payload"}
    prefix = json.dumps(options, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return (prefix[:-1] + ',"payload":' + raw_payload + "}").encode("utf-8")


def _go_preview(project, method, sample=None, *, raw_request=None):
    try:
        token = project_history_token(project)
        with _GO_PREVIEW_CLIENT.stream(
            method, private_destination_tools_url("delivery-preview/"),
            content=_go_preview_request(sample, raw_request) if raw_request is not None else None,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Hookstride-Project": str(project.id),
                **({"Content-Type": "application/json"} if raw_request is not None else {}),
            },
        ) as response:
            if not canonical_destination_tool_response(response):
                raise GoPreviewUnavailable
            if response.status_code in (400, 413) and method == "POST":
                raise ValidationError({"detail": "Invalid or oversized preview input."})
            response.raise_for_status()
            raw = bytearray()
            for chunk in response.iter_bytes():
                raw.extend(chunk)
                if len(raw) > PREVIEW_OUTPUT_BYTES * 6 + 1024:
                    raise GoPreviewUnavailable
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise GoPreviewUnavailable
        if method == "GET":
            if result.get("available") is not True:
                raise GoPreviewUnavailable
            return {"available": True}
        content = result.get("body")
        if (
            not isinstance(content, str)
            or len(content.encode("utf-8")) > PREVIEW_OUTPUT_BYTES
            or len(content.encode("utf-8")) != result.get("bytes")
            or result.get("payload_format") != sample["payload_format"]
            or result.get("sample_event_id") != str(PREVIEW_ID)
            or result.get("sample_created_at") != PREVIEW_TIME.isoformat()
        ):
            raise GoPreviewUnavailable
        return {key: result[key] for key in (
            "body", "bytes", "payload_format", "sample_event_id", "sample_created_at",
        )}
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError):
        raise GoPreviewUnavailable from None


def _bounded_tree(value):
    pending = [(value, 0)]
    nodes = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if depth > 24 or nodes > 4096:
            raise ValueError("Sample JSON is too complex.")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)


class DeliveryPayloadPreviewView(ControlPlaneAuthenticatedView):
    parser_classes = [JSONParser]

    def _project(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if not settings.WEBHOOK_INGRESS_ENABLED:
            raise Http404
        if uses_go_history(project):
            if not go_destination_payload_available(project):
                raise Http404
            return project
        try:
            require_django_delivery(project.pk)
        except DjangoDeliveryDisabled:
            raise Http404 from None
        return project

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = self._project(request, project_id)
        body = _go_preview(project, "GET") if uses_go_history(project) else {"available": True}
        return Response(body, headers={"Cache-Control": "private, no-store"})

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def post(self, request, project_id):
        project = self._project(request, project_id)
        # Bound the request independently of the normal event ingestion limit.
        if len(request.body) > PREVIEW_REQUEST_BYTES:
            return Response({"detail": "Preview request exceeds 24 KiB."}, status=413)
        try:
            data = request.data
        except (RecursionError, ValueError):
            raise ValidationError({
                "detail": "Invalid or excessively nested preview JSON.",
            }) from None
        if not isinstance(data, dict) or set(data) != {
            "payload_format", "field_map", "event_type", "payload",
        }:
            raise ValidationError({
                "detail": "Provide only format, field map, sample event type and sample payload.",
            })
        mode, mapping = data["payload_format"], data["field_map"]
        if (
            mode not in ("envelope", "raw", "mapped")
            or not isinstance(mapping, dict)
            or (mode != "mapped" and mapping)
        ):
            raise ValidationError({
                "detail": "Choose a valid payload format and matching field map.",
            })
        if mode != "envelope":
            require_plan_feature(project, "payload_transformations")
        try:
            validate_event_type(data["event_type"])
            _bounded_tree(data["payload"])
            _bounded_tree(mapping)
            if len(encode_json_payload(data["payload"])) > min(
                PREVIEW_PAYLOAD_BYTES, settings.WEBHOOK_MAX_PAYLOAD_BYTES,
            ):
                raise ValueError("Sample payload is too large.")
            if mode == "mapped":
                validate_field_map(mapping)
            if not uses_go_history(project):
                event = SimpleNamespace(
                    id=PREVIEW_ID, event_type=data["event_type"],
                    created_at=PREVIEW_TIME, payload=data["payload"],
                )
                body = render_body(event, mode, mapping)
                if len(body) > PREVIEW_OUTPUT_BYTES:
                    raise ValueError("Preview output exceeds 64 KiB.")
        except (DjangoValidationError, TypeError, ValueError, RecursionError):
            raise ValidationError({
                "detail": "Invalid or oversized sample payload or field map.",
            }) from None
        if uses_go_history(project):
            return Response(
                _go_preview(project, "POST", data, raw_request=request.body),
                headers={"Cache-Control": "private, no-store"},
            )
        return Response({
            "body": body.decode("utf-8"), "bytes": len(body), "payload_format": mode,
            "sample_event_id": str(PREVIEW_ID), "sample_created_at": PREVIEW_TIME.isoformat(),
        }, headers={"Cache-Control": "private, no-store"})
