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
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    ProjectSubscription,
    WorkspaceAuditEvent,
)
from apps.controlplane.serializers import ControlAPIKeySerializer, ProjectSubscriptionSerializer
from apps.ingress.control_api import RouteInput, SourceInput, _source_dict
from apps.ingress.models import EventRoute, IncomingSource, new_source_secret
from apps.ingress.verification import valid_match_path
from apps.webhooks.models import APIKey, DeliveryAttempt, Endpoint, Event, Project
from apps.webhooks.serializers import EndpointCreateSerializer, EndpointSerializer

from .models import SupportActionApproval

ACTIONS = frozenset({
    "source.create", "source.update", "source.delete",
    "route.create", "route.update", "route.delete",
    "destination.create", "destination.update", "destination.delete",
    "project.update",
})


class ActionInput(serializers.Serializer):
    project_id = serializers.UUIDField()
    action = serializers.ChoiceField(choices=sorted(ACTIONS))
    payload = serializers.DictField()
    approval_id = serializers.UUIDField(required=False)


def _project(request, project_id, *, write=False, action=""):
    if write and not settings.WEBHOOK_INGRESS_ENABLED and action != "project.update":
        raise Http404
    project, membership = get_project_membership(request.user, project_id)
    if write:
        require_role(membership, AccountMembership.Role.DEVELOPER)
    return project




def _authorize_action(user, project, action):
    if action == "project.update":
        _, membership = get_project_membership(user, project.pk)
        require_role(membership, AccountMembership.Role.ADMIN)


def _fingerprint(action, payload):
    value = json.dumps(
        {"action": action, "payload": payload},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


DESTINATION_EXPECTED_FIELDS = {
    "expected_name", "expected_url", "expected_is_active",
}


def _check_expected_destination(endpoint, payload):
    supplied = DESTINATION_EXPECTED_FIELDS & set(payload)
    if not supplied:
        return
    if not set(payload) >= DESTINATION_EXPECTED_FIELDS or (
        endpoint.name != payload["expected_name"]
        or endpoint.url != payload["expected_url"]
        or endpoint.is_active != payload["expected_is_active"]
    ):
        raise ValidationError("Destination details changed. Review them again.")


def _validated(project, action, payload):
    """Validate typed inputs and enforce a hard project boundary before preview."""
    if not isinstance(payload, dict):
        raise ValidationError("Invalid action fields.")
    if action == "project.update":
        if set(payload) != {"name", "expected_name"}:
            raise ValidationError("Unexpected project fields.")
        name = payload["name"]
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise ValidationError("Invalid project name.")
        if project.name != payload["expected_name"]:
            raise ValidationError("Project details changed. Review them again.")
        name = name.strip()
        if project.name == name:
            raise ValidationError("No project changes to apply.")
        return {"current_name": project.name, "new_name": name}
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
        required = {"source_id", "name", "is_active"}
        optional = {
            "reference_path", "expected_name", "expected_is_active",
            "expected_reference_path",
        }
        if not required <= set(payload) or set(payload) - (required | optional):
            raise ValidationError("Invalid connection update fields.")
        try:
            source_id = uuid.UUID(str(payload["source_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid connection.") from None
        source = get_object_or_404(IncomingSource, pk=source_id, project=project)
        expected = {"expected_name", "expected_is_active", "expected_reference_path"}
        if expected & set(payload) and (
            not set(payload) >= expected
            or source.name != payload["expected_name"]
            or source.is_active != payload["expected_is_active"]
            or source.reference_path != payload["expected_reference_path"]
        ):
            raise ValidationError("Connection details changed. Review them again.")
        if not isinstance(payload["name"], str) or not 1 <= len(payload["name"]) <= 120:
            raise ValidationError("Invalid connection name.")
        if not isinstance(payload["is_active"], bool):
            raise ValidationError("Invalid connection status.")
        path = payload.get("reference_path", source.reference_path)
        if not isinstance(path, str) or len(path) > 160:
            raise ValidationError("Invalid reference field path.")
        if path and not valid_match_path(path):
            raise ValidationError("Invalid reference field path.")
        if source.routing != "reference" and path != source.reference_path:
            raise ValidationError("Reference path is not editable for event-rule connections.")
        if (source.name, source.is_active, source.reference_path) == (
            payload["name"], payload["is_active"], path,
        ):
            raise ValidationError("No connection changes to apply.")
        return {
            "source_id": str(source.pk),
            "current_name": source.name, "new_name": payload["name"],
            "current_active": source.is_active, "new_active": payload["is_active"],
            "current_reference_path": source.reference_path,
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
        required = {"route_id", "endpoint", "event_pattern", "is_active"}
        expected = {
            "expected_endpoint", "expected_event_pattern", "expected_is_active",
            "expected_match_path", "expected_match_value",
        }
        optional = {"match_path", "match_value"} | expected
        if not required <= set(payload) or set(payload) - (required | optional):
            raise ValidationError("Invalid route update fields.")
        try:
            route_id = uuid.UUID(str(payload["route_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid route.") from None
        route = get_object_or_404(EventRoute, pk=route_id, source__project=project)
        if route.source.routing != "rules":
            raise ValidationError("This connection does not use event routes.")
        if expected & set(payload) and (
            not set(payload) >= expected
            or str(route.endpoint_id) != str(payload["expected_endpoint"])
            or route.event_pattern != payload["expected_event_pattern"]
            or route.is_active != payload["expected_is_active"]
            or route.match_path != payload["expected_match_path"]
            or route.match_value != payload["expected_match_value"]
        ):
            raise ValidationError("Route details changed. Review them again.")
        ser = RouteInput(data={
            "source": str(route.source_id),
            "endpoint": payload["endpoint"],
            "event_pattern": payload["event_pattern"],
            "match_path": payload.get("match_path", route.match_path),
            "match_value": payload.get("match_value", route.match_value),
        })
        ser.is_valid(raise_exception=True)
        endpoint = get_object_or_404(
            Endpoint, pk=ser.validated_data["endpoint"], project=project,
        )
        if not isinstance(payload["is_active"], bool):
            raise ValidationError("Invalid route status.")
        if payload["is_active"] and not endpoint.is_active:
            raise ValidationError("Activate the destination before enabling this route.")
        values = ser.validated_data
        if (
            str(route.endpoint_id) == str(endpoint.pk)
            and route.event_pattern == values["event_pattern"]
            and route.match_path == values.get("match_path", "")
            and route.match_value == values.get("match_value", "")
            and route.is_active == payload["is_active"]
        ):
            raise ValidationError("No route changes to apply.")
        return {
            "route_id": str(route.pk),
            "current_destination": str(route.endpoint_id), "new_destination": str(endpoint.pk),
            "current_event_pattern": route.event_pattern,
            "new_event_pattern": values["event_pattern"],
            "current_match_path": route.match_path,
            "new_match_path": values.get("match_path", ""),
            "current_match_value": route.match_value,
            "new_match_value": values.get("match_value", ""),
            "current_active": route.is_active, "new_active": payload["is_active"],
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
    if action == "destination.create":
        if set(payload) != {"name", "url"}:
            raise ValidationError("A destination name and URL are required.")
        ser = EndpointCreateSerializer(data=payload)
        ser.is_valid(raise_exception=True)
        return {"name": ser.validated_data["name"],
                "url": ser.validated_data["url"]}
    if action == "destination.update":
        required = {"destination_id", "name", "url", "is_active"}
        if not required <= set(payload) or set(payload) - (required | DESTINATION_EXPECTED_FIELDS):
            raise ValidationError("Invalid destination update fields.")
        try:
            destination_id = uuid.UUID(str(payload["destination_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid destination.") from None
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        _check_expected_destination(endpoint, payload)
        serializer = EndpointSerializer(
            endpoint, data={
                "name": payload["name"], "url": payload["url"],
                "is_active": payload["is_active"],
            }, partial=True,
        )
        serializer.is_valid(raise_exception=True)
        return {
            "destination_id": str(endpoint.pk), "name": serializer.validated_data["name"],
            "previous_url": endpoint.url, "url": serializer.validated_data["url"],
            "previous_active": endpoint.is_active,
            "is_active": serializer.validated_data["is_active"],
        }
    if action == "destination.delete":
        if "destination_id" not in payload or set(payload) - (
            {"destination_id"} | DESTINATION_EXPECTED_FIELDS
        ):
            raise ValidationError("Invalid destination delete fields.")
        try:
            destination_id = uuid.UUID(str(payload["destination_id"]))
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid destination.") from None
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        _check_expected_destination(endpoint, payload)
        if (endpoint.events.exists() or endpoint.incoming_routes.exists()
                or endpoint.reference_bindings.exists()
                or endpoint.incoming_route_receipts.exists()
                or endpoint.reference_registration_keys.exists()):
            raise ValidationError(
                "This destination has delivery history or dependencies. Disable it instead."
            )
        return {"destination_id": str(endpoint.pk), "name": endpoint.name,
                "url": endpoint.url}
    raise ValidationError("Unsupported action.")


def _perform(project, action, payload):
    if action == "project.update":
        current = Project.objects.select_for_update().get(pk=project.pk)
        if current.name != payload["expected_name"]:
            raise ValidationError("Project details changed. Review them again.")
        current.name = payload["name"].strip()
        current.save(update_fields=["name", "updated_at"])
        return {"id": str(current.pk), "name": current.name}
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
        if "expected_name" in payload and (
            source.name != payload["expected_name"]
            or source.is_active != payload["expected_is_active"]
            or source.reference_path != payload["expected_reference_path"]
        ):
            raise ValidationError("Connection details changed. Review them again.")
        path = payload.get("reference_path", source.reference_path)
        if (path and not valid_match_path(path)) or (
            source.routing != "reference" and path != source.reference_path
        ):
            raise ValidationError("Invalid reference field path.")
        source.name = payload["name"]
        source.is_active = payload["is_active"]
        source.reference_path = path
        source.save(update_fields=["name", "is_active", "reference_path", "updated_at"])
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
        if "expected_endpoint" in payload and (
            str(route.endpoint_id) != str(payload["expected_endpoint"])
            or route.event_pattern != payload["expected_event_pattern"]
            or route.is_active != payload["expected_is_active"]
            or route.match_path != payload["expected_match_path"]
            or route.match_value != payload["expected_match_value"]
        ):
            raise ValidationError("Route details changed. Review them again.")
        validated = RouteInput(data={
            "source": str(route.source_id),
            "endpoint": payload["endpoint"],
            "event_pattern": payload["event_pattern"],
            "match_path": payload.get("match_path", route.match_path),
            "match_value": payload.get("match_value", route.match_value),
        })
        validated.is_valid(raise_exception=True)
        endpoint = get_object_or_404(
            Endpoint, pk=validated.validated_data["endpoint"], project=project,
        )
        if payload["is_active"] and not endpoint.is_active:
            raise ValidationError("Activate the destination before enabling this route.")
        route.endpoint = endpoint
        route.event_pattern = validated.validated_data["event_pattern"]
        route.match_path = validated.validated_data.get("match_path", "")
        route.match_value = validated.validated_data.get("match_value", "")
        route.is_active = payload["is_active"]
        try:
            route.save(update_fields=[
                "endpoint", "event_pattern", "match_path", "match_value", "is_active",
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
    if action == "destination.create":
        ser = EndpointCreateSerializer(data=payload)
        ser.is_valid(raise_exception=True)
        endpoint = ser.save(project=project)
        return {"id": str(endpoint.pk), "name": endpoint.name,
                "one_time_secret": endpoint.signing_secret}
    if action == "destination.update":
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=payload["destination_id"], project=project,
        )
        _check_expected_destination(endpoint, payload)
        ser = EndpointSerializer(
            endpoint, data={
                "name": payload["name"], "url": payload["url"],
                "is_active": payload["is_active"],
            }, partial=True,
        )
        ser.is_valid(raise_exception=True)
        ser.save()
        return {"id": str(endpoint.pk), "name": endpoint.name,
                "url": endpoint.url, "is_active": endpoint.is_active}
    if action == "destination.delete":
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=payload["destination_id"], project=project,
        )
        _check_expected_destination(endpoint, payload)
        if (endpoint.events.exists() or endpoint.incoming_routes.exists()
                or endpoint.reference_bindings.exists()
                or endpoint.incoming_route_receipts.exists()
                or endpoint.reference_registration_keys.exists()):
            raise ValidationError(
                "This destination has retained history or dependencies. Disable it instead."
            )
        try:
            endpoint.delete()
        except ProtectedError:
            raise ValidationError("This destination has retained history.") from None
        return {"deleted": True}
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
        # Key metadata is read-only and excludes digests, raw values and
        # signing credentials. Payment history follows the billing API's
        # owner-only boundary and makes no payment-provider requests.
        _, membership = get_project_membership(request.user, project.pk)
        subscription = ProjectSubscription.objects.filter(project=project).first()
        keys = APIKey.objects.filter(project=project).order_by("-created_at")[:50]
        billing = None
        if membership.role == AccountMembership.Role.OWNER and subscription:
            billing = {
                "records": [
                    {
                        "reference": record.external_id,
                        "plan_code": record.plan_code,
                        "amount_minor": record.amount_minor,
                        "currency": record.currency,
                        "status": record.status,
                        "created_at": record.created_at,
                    }
                    for record in BillingRecord.objects.filter(
                        subscription=subscription
                    ).order_by("-created_at")[:10]
                ],
            }
        response = Response({
            "project": {
                "id": str(project.pk),
                "name": project.name,
                "is_active": project.is_active,
            },
            "subscription": (
                ProjectSubscriptionSerializer(subscription).data if subscription else None
            ),
            "api_keys": ControlAPIKeySerializer(keys, many=True).data,
            "billing": billing,
            "sources": [
                {**_source_dict(s), "signing_configured": bool(s.signing_secret)}
                for s in IncomingSource.objects.filter(project=project)[:100]
            ],
            "routes": [
                {"id": str(r.pk), "source": str(r.source_id), "endpoint": str(r.endpoint_id),
                 "event_pattern": r.event_pattern, "is_active": r.is_active,
                 "match_path": r.match_path, "match_value": r.match_value}
                for r in EventRoute.objects.filter(source__project=project)[:100]
            ],
            "destinations": [
                {"id": str(d.pk), "name": d.name, "url": d.url,
                 "is_active": d.is_active,
                 "signing_configured": bool(d.signing_secret_ciphertext or d.signing_secret_legacy)}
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
        project = _project(
            request, data["project_id"], write=True, action=data["action"]
        )
        _authorize_action(request.user, project, data["action"])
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
        project = _project(
            request, data["project_id"], write=True, action=data["action"]
        )
        _authorize_action(request.user, project, data["action"])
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
        if data["action"] == "project.update":
            WorkspaceAuditEvent.objects.create(
                account=project.account, actor=request.user,
                action="project.updated", subject=str(project.pk),
                metadata={"name": result["name"]},
            )
        approval.confirmed_at = timezone.now()
        approval.save(update_fields=["confirmed_at"])
        response = Response({"success": True, "result": result})
        response["Cache-Control"] = "private, no-store"
        return response
