"""Authenticated simulation against saved, published routing configuration."""

import json
from uuid import UUID

import httpx
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.destinations.payload_preview import _bounded_tree
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.go_history import go_api_url, project_history_token, uses_go_history
from apps.ingress.control_api import _project
from apps.ingress.models import IncomingSource
from apps.ingress.routing import resolve_destinations
from apps.webhooks.models import Endpoint, Project
from apps.webhooks.payloads import encode_json_payload, validate_event_type

_GO_CLIENT = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)


class RoutingPreviewUnavailable(APIException):
    status_code = 503
    default_detail = "Published routing preview is temporarily unavailable."


def _go_preview(project, source, body):
    try:
        token = project_history_token(project)
        path = f"inbound-sources/{source.pk}/routing-preview/"
        with _GO_CLIENT.stream(
            "POST", go_api_url(path), content=body,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Hookstride-Project": str(project.pk),
                "Content-Type": "application/json",
            },
        ) as response:
            if response.headers.get("X-Hookstride-Data-Plane") != "go":
                raise RoutingPreviewUnavailable
            if response.status_code == 400:
                raise ValidationError("Invalid routing sample.")
            response.raise_for_status()
            raw = bytearray()
            for chunk in response.iter_bytes():
                raw.extend(chunk)
                if len(raw) > 4096:
                    raise RoutingPreviewUnavailable
        data = json.loads(raw)
        if (
            not isinstance(data, dict) or data.get("project") != str(project.pk)
            or data.get("source") != str(source.pk) or data.get("preview_only") is not True
            or data.get("basis") != "published" or not isinstance(data.get("destination_ids"), list)
            or len(data["destination_ids"]) > 25
        ):
            raise RoutingPreviewUnavailable
        ids = [UUID(value) for value in data["destination_ids"]]
        if len(set(ids)) != len(ids):
            raise RoutingPreviewUnavailable
        return ids
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise RoutingPreviewUnavailable from None


class IncomingRoutingPreviewView(ControlPlaneAuthenticatedView):
    parser_classes = [JSONParser]

    @extend_schema(request={"application/json": dict}, responses={200: dict})
    def post(self, request, project_id, source_id):
        project = _project(request, project_id, write=True)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404
        source = get_object_or_404(
            IncomingSource, pk=source_id, project=project, routing="rules",
            reference_path="", is_active=True,
        )
        if len(request.body) > 24 * 1024:
            return Response({"detail": "Preview request exceeds 24 KiB."}, status=413)
        try:
            data = request.data
            if not isinstance(data, dict) or set(data) != {"event_type", "payload"}:
                raise ValueError
            validate_event_type(data["event_type"])
            if not isinstance(data["payload"], dict):
                raise ValueError
            _bounded_tree(data["payload"])
            if len(encode_json_payload(data["payload"])) > 16 * 1024:
                raise ValueError
        except (DjangoValidationError, ValueError, TypeError, RecursionError):
            raise ValidationError("Provide a bounded event type and JSON object payload.") from None
        if source.uses_go:
            if not uses_go_history(project):
                raise RoutingPreviewUnavailable
            ids = _go_preview(project, source, request.body)
            basis = "published"
        else:
            try:
                require_django_delivery(project.pk)
            except DjangoDeliveryDisabled:
                raise Http404 from None
            ids = resolve_destinations(source, data["event_type"], data["payload"], "")
            basis = "saved"
        endpoints = list(Endpoint.objects.filter(
            project=project, pk__in=ids, is_active=True,
        ).order_by("id").values("id", "name"))
        if len(endpoints) != len(ids):
            raise RoutingPreviewUnavailable
        return Response({
            "source": str(source.pk), "basis": basis, "preview_only": True,
            "destinations": [{"id": str(row["id"]), "name": row["name"]} for row in endpoints],
        }, headers={"Cache-Control": "private, no-store"})
