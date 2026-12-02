"""Authenticated, non-delivering preview of a user-supplied synthetic event."""
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.go_history import uses_go_history
from apps.ingress.delivery_contracts import render_body, validate_field_map
from apps.webhooks.payloads import encode_json_payload, validate_event_type

PREVIEW_REQUEST_BYTES = 24 * 1024
PREVIEW_PAYLOAD_BYTES = 16 * 1024
PREVIEW_OUTPUT_BYTES = 64 * 1024
PREVIEW_ID = UUID("00000000-0000-4000-8000-000000000001")
PREVIEW_TIME = datetime(2026, 1, 1, tzinfo=UTC)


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
        if not settings.WEBHOOK_INGRESS_ENABLED or uses_go_history(project):
            raise Http404
        try:
            require_django_delivery(project.pk)
        except DjangoDeliveryDisabled:
            raise Http404 from None
        return project

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        self._project(request, project_id)
        return Response({
            "available": True,
            "fallback_available": settings.WEBHOOK_PAYLOAD_FALLBACK_ENABLED,
        }, headers={"Cache-Control": "private, no-store"})

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def post(self, request, project_id):
        self._project(request, project_id)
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
        try:
            validate_event_type(data["event_type"])
            _bounded_tree(data["payload"])
            _bounded_tree(mapping)
            if len(encode_json_payload(data["payload"])) > min(
                PREVIEW_PAYLOAD_BYTES, settings.WEBHOOK_MAX_PAYLOAD_BYTES,
            ):
                raise ValueError("Sample payload is too large.")
            event = SimpleNamespace(
                id=PREVIEW_ID, event_type=data["event_type"],
                created_at=PREVIEW_TIME, payload=data["payload"],
            )
            if mode == "mapped":
                validate_field_map(
                    mapping, allow_fallback=settings.WEBHOOK_PAYLOAD_FALLBACK_ENABLED
                )
            body = render_body(event, mode, mapping)
            if len(body) > PREVIEW_OUTPUT_BYTES:
                raise ValueError("Preview output exceeds 64 KiB.")
        except (DjangoValidationError, TypeError, ValueError, RecursionError):
            raise ValidationError({
                "detail": "Invalid or oversized sample payload or field map.",
            }) from None
        return Response({
            "body": body.decode("utf-8"), "bytes": len(body), "payload_format": mode,
            "sample_event_id": str(PREVIEW_ID), "sample_created_at": PREVIEW_TIME.isoformat(),
        }, headers={"Cache-Control": "private, no-store"})
