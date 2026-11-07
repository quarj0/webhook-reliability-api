"""Explicit, scoped customer-approved connection operations.

No model-generated action calls are accepted. The user must inspect a preview
and confirm via the dedicated first-party UI. Sensitive fields never enter chat.
"""
import hashlib
import json
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.ingress.control_api import RouteInput, SourceInput, _source_dict
from apps.ingress.models import EventRoute, IncomingSource, new_source_secret
from apps.ingress.verification import valid_match_path
from apps.webhooks.models import DeliveryAttempt, Endpoint, Event
from apps.webhooks.serializers import EndpointCreateSerializer, EndpointSerializer

from .models import SupportActionApproval

ACTIONS = frozenset({
    "source.create", "source.update", "source.delete",
    "route.create", "route.update", "route.delete",
    "destination.create", "destination.update", "destination.delete",
})


class ActionInput(serializers.Serializer):
    project_id = serializers.UUIDField()
    action = serializers.ChoiceField(choices=sorted(ACTIONS))
    payload = serializers.DictField()
    approval_id = serializers.UUIDField(required=False)


def _project(request, project_id, *, write=False):
    if not settings.WEBHOOK_INGRESS_ENABLED:
        raise Http404
    project, membership = get_project_membership(request.user, project_id)
    if write:
        require_role(membership, AccountMembership.Role.DEVELOPER)
    return project


def _fingerprint(action, payload):
    value = json.dumps(
        {"action": action, "payload": payload},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _validated(project, action, payload):
    """Validate typed inputs and enforce a hard project boundary before preview."""
    if not isinstance(payload, dict):
        raise ValidationError("Invalid action fields.")
    if action == "source.create":
        ser = SourceInput(data=payload)
        ser.is_valid(raise_exception=True)
        if set(payload) - {
            "name", "provider", "routing", "reference_path", "signing_secret",
            "default_destination",
        }:
            raise ValidationError("Unexpected connection fields.")
        destination_id = ser.validated_data.get("default_destination")
        if destination_id and ser.validated_data["routing"] != "rules":
            raise ValidationError("A default destination requires event-rule routing.")
        destination = (
            get_object_or_404(
                Endpoint, pk=destination_id, project=project, is_active=True,
            )
            if destination_id else None
        )
        return {
            "name": ser.validated_data["name"],
            "provider": ser.validated_data["provider"],
            "routing": ser.validated_data["routing"],
            "reference_path": ser.validated_data.get("reference_path", ""),
            "credential_included": bool(ser.validated_data.get("signing_secret")),
            "default_destination": str(destination.pk) if destination else None,
            "default_destination_name": destination.name if destination else None,
        }
    if action == "source.update":
        expected_keys = {
            "source_id", "name", "is_active", "reference_path",
            "expected_name", "expected_is_active", "expected_reference_path",
        }
        if set(payload) != expected_keys:
            raise ValidationError("Only connection name, status and reference path can be edited.")
        try:
            source_id = uuid.UUID(str(payload["source_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid source.") from None
        source = get_object_or_404(IncomingSource, pk=source_id, project=project)
        if (
            source.name != payload["expected_name"]
            or source.is_active != payload["expected_is_active"]
            or source.reference_path != payload["expected_reference_path"]
        ):
            raise ValidationError("Connection details changed. Review them again.")
        if not isinstance(payload["name"], str) or not 1 <= len(payload["name"]) <= 120:
            raise ValidationError("Invalid connection name.")
        if not isinstance(payload["is_active"], bool):
            raise ValidationError("Invalid connection status.")
        if not isinstance(payload["reference_path"], str):
            raise ValidationError("Invalid reference path.")
        path = payload["reference_path"]
        if (
            len(path) > 160 or (path and not valid_match_path(path))
            or (source.routing != "reference" and path != source.reference_path)
        ):
            raise ValidationError("Invalid reference path for this connection.")
        if all((
            source.name == payload["name"],
            source.is_active == payload["is_active"],
            source.reference_path == path,
        )):
            raise ValidationError("No connection changes to apply.")
        return {
            "source_id": str(source.pk), "current_name": source.name,
            "new_name": payload["name"], "current_active": source.is_active,
            "new_active": payload["is_active"], "current_reference_path": source.reference_path,
            "new_reference_path": path,
        }
    if action == "source.delete":
        if set(payload) != {"source_id"}:
            raise ValidationError("Unexpected connection fields.")
        try:
            source_id = uuid.UUID(str(payload["source_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid source.") from None
        source = get_object_or_404(IncomingSource, pk=source_id, project=project)
        if (source.messages.exists() or source.receipts.exists()
                or source.routes.exists() or source.bindings.exists()
                or source.registration_keys.exists()):
            raise ValidationError(
                "This connection has history or dependencies. Disable it instead."
            )
        return {"source_id": str(source.pk), "name": source.name}
    if action == "route.create":
        if set(payload) - {"source", "endpoint", "event_pattern",
                           "match_path", "match_value"}:
            raise ValidationError("Unexpected route fields.")
        ser = RouteInput(data=payload)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        source = get_object_or_404(
            IncomingSource, pk=data["source"], project=project, routing="rules"
        )
        endpoint = get_object_or_404(
            Endpoint, pk=data["endpoint"], project=project, is_active=True
        )
        return {"source": str(source.pk), "endpoint": str(endpoint.pk),
                "event_pattern": data["event_pattern"],
                "match_path": data.get("match_path", ""),
                "match_value": data.get("match_value", "")}
    if action == "route.update":
        expected_keys = {
            "route_id", "endpoint", "event_pattern", "match_path",
            "match_value", "is_active", "expected_endpoint",
            "expected_event_pattern", "expected_match_path",
            "expected_match_value", "expected_is_active",
        }
        if set(payload) != expected_keys:
            raise ValidationError("Unexpected route fields.")
        try:
            route_id = uuid.UUID(str(payload["route_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid route.") from None
        route = get_object_or_404(
            EventRoute, pk=route_id, source__project=project,
        )
        if (
            str(route.endpoint_id) != str(payload["expected_endpoint"])
            or route.event_pattern != payload["expected_event_pattern"]
            or route.match_path != payload["expected_match_path"]
            or route.match_value != payload["expected_match_value"]
            or route.is_active != payload["expected_is_active"]
        ):
            raise ValidationError("Route details changed. Review them again.")
        if not isinstance(payload["is_active"], bool):
            raise ValidationError("Invalid route status.")
        ser = RouteInput(data={
            "source": str(route.source_id),
            "endpoint": payload["endpoint"],
            "event_pattern": payload["event_pattern"],
            "match_path": payload["match_path"],
            "match_value": payload["match_value"],
        })
        ser.is_valid(raise_exception=True)
        target = get_object_or_404(
            Endpoint, pk=ser.validated_data["endpoint"], project=project,
        )
        if not target.is_active and payload["is_active"]:
            raise ValidationError("Choose an active destination to enable a route.")
        changes = {
            "endpoint_id": target.pk,
            "event_pattern": ser.validated_data["event_pattern"],
            "match_path": ser.validated_data.get("match_path", ""),
            "match_value": ser.validated_data.get("match_value", ""),
            "is_active": payload["is_active"],
        }
        if all(getattr(route, key) == value for key, value in changes.items()):
            raise ValidationError("No route changes to apply.")
        return {
            "route_id": str(route.pk), "source_id": str(route.source_id),
            "current_destination": str(route.endpoint_id),
            "new_destination": str(target.pk),
            "current_event_pattern": route.event_pattern,
            "new_event_pattern": changes["event_pattern"],
            "current_active": route.is_active, "new_active": changes["is_active"],
            "current_match_path": route.match_path,
            "new_match_path": changes["match_path"],
            "current_match_value": route.match_value,
            "new_match_value": changes["match_value"],
        }
    if action == "route.delete":
        if set(payload) != {"route_id"}:
            raise ValidationError("Unexpected route fields.")
        try:
            route_id = uuid.UUID(str(payload["route_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid route.") from None
        route = get_object_or_404(EventRoute, pk=route_id, source__project=project)
        return {"route_id": str(route.pk)}
    if action in ("destination.update", "destination.delete"):
        expected_keys = {
            "destination_id", "expected_url", "expected_name", "expected_is_active",
        }
        if action == "destination.update":
            expected_keys |= {"url", "name", "is_active"}
        if set(payload) != expected_keys:
            raise ValidationError("Unexpected destination fields.")
        try:
            destination_id = uuid.UUID(str(payload["destination_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid destination.") from None
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        if (
            endpoint.url != payload["expected_url"]
            or endpoint.name != payload["expected_name"]
            or endpoint.is_active != payload["expected_is_active"]
        ):
            raise ValidationError("Destination details changed. Review them again.")
        previous = {
            "destination_id": str(endpoint.pk), "name": endpoint.name,
            "current_url": endpoint.url, "active": endpoint.is_active,
        }
        if action == "destination.delete":
            if (
                endpoint.events.exists() or endpoint.incoming_routes.exists()
                or endpoint.reference_bindings.exists()
                or endpoint.incoming_route_receipts.exists()
                or endpoint.reference_registration_keys.exists()
            ):
                raise ValidationError(
                    "This destination has delivery history or active dependencies. "
                    "Disable it instead to preserve its records."
                )
            return {**previous, "delete": True}
        if (
            not isinstance(payload["url"], str)
            or not isinstance(payload["name"], str)
            or not isinstance(payload["is_active"], bool)
        ):
            raise ValidationError("Invalid destination changes.")
        ser = EndpointSerializer(
            endpoint,
            data={key: payload[key] for key in ("name", "url", "is_active")},
            partial=True,
        )
        ser.is_valid(raise_exception=True)
        values = ser.validated_data
        if not any(getattr(endpoint, key) != values[key] for key in values):
            raise ValidationError("No destination changes to apply.")
        return {
            **previous,
            "new_name": values["name"],
            "new_url": values["url"],
            "new_active": values["is_active"],
        }
    if action == "destination.create":
        if set(payload) != {"name", "url"}:
            raise ValidationError("A destination name and URL are required.")
        ser = EndpointCreateSerializer(data=payload)
        ser.is_valid(raise_exception=True)
        return {"name": ser.validated_data["name"],
                "url": ser.validated_data["url"]}
    raise ValidationError("Unsupported action.")


def _perform(project, action, payload):
    if action == "source.create":
        ser = SourceInput(data=payload)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data.copy()
        destination_id = data.pop("default_destination", None)
        if destination_id and data["routing"] != "rules":
            raise ValidationError("A default destination requires event-rule routing.")
        destination = (
            get_object_or_404(
                Endpoint, pk=destination_id, project=project, is_active=True,
            )
            if destination_id else None
        )
        credential = data.pop("signing_secret", "") or new_source_secret()
        active = not (data["provider"] == "stripe" and not payload.get("signing_secret"))
        source = IncomingSource.objects.create(
            project=project, signing_secret=credential, is_active=active, **data
        )
        result = _source_dict(source)
        if destination:
            route = EventRoute.objects.create(
                source=source, endpoint=destination, event_pattern="*",
            )
            result["default_route"] = {
                "id": str(route.pk),
                "endpoint": str(destination.pk),
                "event_pattern": "*",
            }
        if source.provider == "custom":
            result["one_time_secret"] = source.get_signing_secret()
        return result
    if action == "source.update":
        source = get_object_or_404(
            IncomingSource.objects.select_for_update(),
            pk=payload["source_id"], project=project,
        )
        if (
            source.name != payload["expected_name"]
            or source.is_active != payload["expected_is_active"]
            or source.reference_path != payload["expected_reference_path"]
        ):
            raise ValidationError("Connection details changed. Review them again.")
        if source.routing != "reference" and payload["reference_path"] != source.reference_path:
            raise ValidationError("Reference path cannot change for this connection.")
        if not valid_match_path(payload["reference_path"]) and payload["reference_path"]:
            raise ValidationError("Invalid reference path.")
        source.name = payload["name"]
        source.is_active = payload["is_active"]
        source.reference_path = payload["reference_path"]
        source.save(update_fields=[
            "name", "is_active", "reference_path", "updated_at",
        ])
        return _source_dict(source)
    if action == "source.delete":
        source = get_object_or_404(
            IncomingSource.objects.select_for_update(),
            pk=payload["source_id"], project=project,
        )
        if (source.messages.exists() or source.receipts.exists()
                or source.routes.exists() or source.bindings.exists()
                or source.registration_keys.exists()):
            raise ValidationError("This connection cannot be deleted. Disable it instead.")
        try:
            source.delete()
        except ProtectedError:
            raise ValidationError("This connection has retained history.") from None
        return {"deleted": True}
    if action == "route.create":
        ser = RouteInput(data=payload)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        source = get_object_or_404(
            IncomingSource, pk=data["source"], project=project, routing="rules"
        )
        endpoint = get_object_or_404(
            Endpoint, pk=data["endpoint"], project=project, is_active=True
        )
        try:
            route = EventRoute.objects.create(
                source=source, endpoint=endpoint,
                event_pattern=data["event_pattern"],
                match_path=data.get("match_path", ""),
                match_value=data.get("match_value", ""),
            )
        except IntegrityError:
            raise ValidationError("This route already exists.") from None
        return {"id": str(route.pk)}
    if action == "route.update":
        route = get_object_or_404(
            EventRoute.objects.select_for_update(),
            pk=payload["route_id"], source__project=project,
        )
        if (
            str(route.endpoint_id) != str(payload["expected_endpoint"])
            or route.event_pattern != payload["expected_event_pattern"]
            or route.match_path != payload["expected_match_path"]
            or route.match_value != payload["expected_match_value"]
            or route.is_active != payload["expected_is_active"]
        ):
            raise ValidationError("Route details changed. Review them again.")
        ser = RouteInput(data={
            "source": str(route.source_id),
            "endpoint": payload["endpoint"],
            "event_pattern": payload["event_pattern"],
            "match_path": payload["match_path"],
            "match_value": payload["match_value"],
        })
        ser.is_valid(raise_exception=True)
        target = get_object_or_404(
            Endpoint, pk=ser.validated_data["endpoint"], project=project,
        )
        if not target.is_active and payload["is_active"]:
            raise ValidationError("Choose an active destination to enable a route.")
        route.endpoint = target
        route.event_pattern = ser.validated_data["event_pattern"]
        route.match_path = ser.validated_data.get("match_path", "")
        route.match_value = ser.validated_data.get("match_value", "")
        route.is_active = payload["is_active"]
        try:
            route.save(update_fields=[
                "endpoint", "event_pattern", "match_path",
                "match_value", "is_active",
            ])
        except IntegrityError:
            raise ValidationError("A matching route already exists.") from None
        return {"id": str(route.pk), "is_active": route.is_active}
    if action == "route.delete":
        route = get_object_or_404(
            EventRoute.objects.select_for_update(),
            pk=payload["route_id"], source__project=project,
        )
        route.delete()
        return {"deleted": True}
    if action in ("destination.update", "destination.delete"):
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=payload["destination_id"], project=project,
        )
        if (
            endpoint.url != payload["expected_url"]
            or endpoint.name != payload["expected_name"]
            or endpoint.is_active != payload["expected_is_active"]
        ):
            raise ValidationError("Destination details changed. Review them again.")
        if action == "destination.delete":
            if (
                endpoint.events.exists() or endpoint.incoming_routes.exists()
                or endpoint.reference_bindings.exists()
                or endpoint.incoming_route_receipts.exists()
                or endpoint.reference_registration_keys.exists()
            ):
                raise ValidationError(
                    "This destination has delivery history or active dependencies. "
                    "Disable it instead."
                )
            try:
                endpoint.delete()
            except ProtectedError:
                raise ValidationError(
                    "Destination has retained dependencies. Disable it instead."
                ) from None
            return {"deleted": True}
        ser = EndpointSerializer(
            endpoint,
            data={key: payload[key] for key in ("name", "url", "is_active")},
            partial=True,
        )
        ser.is_valid(raise_exception=True)
        if not any(
            getattr(endpoint, key) != value
            for key, value in ser.validated_data.items()
        ):
            raise ValidationError("No destination changes to apply.")
        for key, value in ser.validated_data.items():
            setattr(endpoint, key, value)
        endpoint.save(update_fields=[*ser.validated_data, "updated_at"])
        return {
            "id": str(endpoint.pk), "name": endpoint.name,
            "url": endpoint.url, "is_active": endpoint.is_active,
        }
    if action == "destination.create":
        ser = EndpointCreateSerializer(data=payload)
        ser.is_valid(raise_exception=True)
        endpoint = ser.save(project=project)
        return {"id": str(endpoint.pk), "name": endpoint.name,
                "one_time_secret": endpoint.signing_secret}
    raise ValidationError("Unsupported action.")


def diagnostic_hint(status, http_status):
    """Support guidance from typed status codes only, never receiver text."""
    if status == Event.Status.DELIVERED:
        return "Delivered successfully. Confirm the receiver processed the event."
    if status == Event.Status.PENDING:
        return "Queued for delivery. Check whether a retry is scheduled."
    if status == Event.Status.DELIVERING:
        return "A delivery attempt is in progress."
    if http_status in (401, 403):
        return "Receiver rejected authentication. Check its signing verification."
    if http_status == 404:
        return "Receiver path not found. Verify the destination URL."
    if http_status == 429:
        return "Receiver is rate limiting. Check its limits and retry settings."
    if http_status in (408, 504):
        return "Request timed out. Check receiver availability and response time."
    if http_status is not None and 500 <= http_status <= 599:
        return "Receiver returned a server error. Check the receiving application."
    if http_status is not None and 400 <= http_status <= 499:
        return "Receiver rejected the request. Check expected event format."
    if status == Event.Status.FAILED:
        return "Delivery failed without a recorded HTTP response. Check reachability."
    return "Review the delivery attempts in your project dashboard."


class SupportProjectActionView(ControlPlaneAuthenticatedView):
    """Read-only, redacted dashboard snapshot for an authenticated project."""

    @extend_schema(responses={200: dict})
    def get(self, request):
        project_id = request.query_params.get("project_id")
        if not project_id:
            raise ValidationError("Select a project.")
        project = _project(request, project_id)
        events = Event.objects.filter(endpoint__project=project).order_by("-created_at")[:12]
        activity = []
        for event in events:
            attempt = (
                DeliveryAttempt.objects.filter(event=event)
                .order_by("-attempt_number")
                .values("status_code", "duration_ms").first()
            )
            http_status = attempt["status_code"] if attempt else None
            activity.append({
                "id": str(event.pk), "status": event.status,
                "attempts": event.attempt_count,
                "http_status": http_status,
                "duration_ms": attempt["duration_ms"] if attempt else None,
                "hint": diagnostic_hint(event.status, http_status),
            })
        response = Response({
            "sources": [
                _source_dict(s)
                for s in IncomingSource.objects.filter(project=project)[:100]
            ],
            "routes": [
                {"id": str(r.pk), "source": str(r.source_id), "endpoint": str(r.endpoint_id),
                 "event_pattern": r.event_pattern, "is_active": r.is_active,
                 "match_path": r.match_path, "match_value": r.match_value}
                for r in EventRoute.objects.filter(source__project=project)[:100]
            ],
            "destinations": [
                {"id": str(d.pk), "name": d.name, "url": d.url, "is_active": d.is_active}
                for d in Endpoint.objects.filter(project=project)[:100]
            ],
            "activity": activity,
        })
        response["Cache-Control"] = "private, no-store"
        return response


class SupportActionPreviewView(ControlPlaneAuthenticatedView):
    @extend_schema(request=ActionInput, responses={200: dict})
    def post(self, request):
        ser = ActionInput(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        if "approval_id" in data:
            raise ValidationError("Preview cannot consume an existing approval.")
        project = _project(request, data["project_id"], write=True)
        safe = _validated(project, data["action"], data["payload"])
        approval = SupportActionApproval.objects.create(
            user=request.user, project=project, action=data["action"],
            payload_digest=_fingerprint(data["action"], data["payload"]),
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        response = Response({
            "approval_id": str(approval.pk),
            "action": data["action"],
            "preview": safe,
            "expires_at": approval.expires_at,
        })
        response["Cache-Control"] = "private, no-store"
        return response


class SupportActionConfirmView(ControlPlaneAuthenticatedView):
    @extend_schema(request=ActionInput, responses={200: dict})
    @transaction.atomic
    def post(self, request):
        ser = ActionInput(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        if "approval_id" not in data:
            raise ValidationError("Preview and explicit confirmation are required.")
        project = _project(request, data["project_id"], write=True)
        approval = get_object_or_404(
            SupportActionApproval.objects.select_for_update(),
            pk=data["approval_id"], project=project, user=request.user,
        )
        if (approval.confirmed_at or approval.expires_at <= timezone.now()
                or approval.action != data["action"]
                or approval.payload_digest != _fingerprint(data["action"], data["payload"])):
            raise ValidationError("Approval is expired, used, or does not match the preview.")
        # Revalidate all roles, permissions, object ownership and dependencies.
        _validated(project, data["action"], data["payload"])
        result = _perform(project, data["action"], data["payload"])
        approval.confirmed_at = timezone.now()
        approval.save(update_fields=["confirmed_at"])
        response = Response({"success": True, "result": result})
        response["Cache-Control"] = "private, no-store"
        return response
