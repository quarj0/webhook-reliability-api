"""Session-scoped routing mutations with exact source publication revisions."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.ingress_capacity import require_ingress_slot
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.go_inbound_sync import (
    MANAGED_ROUTE_FIELDS,
    managed_route_payload,
    managed_route_rows,
)
from apps.events.delivery_plane import DjangoDeliveryDisabled, require_django_delivery
from apps.events.go_history import uses_go_history
from apps.ingress.control_api import _project, route_inventory_page
from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.route_conditions import advanced_route_available, validate_conditions
from apps.ingress.source_lifecycle import _authorize_locked, _locked_source, _snapshot
from apps.ingress.verification import valid_event_pattern
from apps.webhooks.models import Endpoint, Project


def _route_project(request, project_id, *, write=False):
    project = _project(request, project_id, write=write)
    if project.environment != Project.Environment.PRODUCTION:
        raise Http404
    return project


class RouteLifecycleCreateInput(serializers.Serializer):
    source = serializers.UUIDField()
    endpoint = serializers.UUIDField()
    event_pattern = serializers.CharField(max_length=160)
    conditions = serializers.JSONField()
    source_default = serializers.BooleanField(default=False)

    def validate(self, attrs):
        supplied = set(self.initial_data) if isinstance(self.initial_data, dict) else set()
        required = set(self.fields) - {"source_default"}
        if not required <= supplied <= set(self.fields) or (
            "source_default" in supplied and type(self.initial_data["source_default"]) is not bool
        ):
            raise ValidationError("Provide the source, endpoint, event filter and conditions.")
        return attrs


class RouteLifecycleEditInput(serializers.Serializer):
    expected_revision = serializers.DateTimeField()
    event_pattern = serializers.CharField(max_length=160)
    conditions = serializers.JSONField()
    is_active = serializers.BooleanField()

    def validate(self, attrs):
        if (
            not isinstance(self.initial_data, dict) or set(self.initial_data) != set(self.fields)
            or type(self.initial_data["is_active"]) is not bool
        ):
            raise ValidationError("Provide the exact revision, filter, conditions and route state.")
        return attrs


class RouteLifecycleDeleteInput(serializers.Serializer):
    expected_revision = serializers.DateTimeField()

    def validate(self, attrs):
        if not isinstance(self.initial_data, dict) or set(self.initial_data) != set(self.fields):
            raise ValidationError("Provide only the exact source revision.")
        return attrs


def _routes(project):
    return EventRoute.objects.filter(
        source__project=project, endpoint__project=project,
        source__routing=IncomingSource.Routing.RULES,
    )


def _route_dict(route):
    return {
        "id": str(route.pk), "source": str(route.source_id), "endpoint": str(route.endpoint_id),
        "event_pattern": route.effective_event_pattern,
        "conditions": route.conditions, "is_active": route.is_active,
        "is_source_default": route.is_source_default,
        "match_path": route.match_path, "match_value": route.match_value,
        "source_revision": route.source.updated_at.isoformat(),
    }


def _validate_runtime(project, source, *, enabling=False):
    if source.routing != "rules" or (source.uses_go and source.reference_path):
        raise ValidationError("This source does not support event-filter routing.")
    if enabling and not source.is_active:
        raise ValidationError("Activate the source before creating or enabling a route.")
    if source.uses_go:
        if not uses_go_history(project):
            raise ValidationError("Managed ingress is not commissioned for this project.")
    else:
        try:
            require_django_delivery(project.pk)
        except DjangoDeliveryDisabled:
            raise ValidationError("This source has not been transferred to Go.") from None


def _desired(source, data, *, route=None):
    pattern = data["event_pattern"]
    if not valid_event_pattern(pattern):
        raise ValidationError({"event_pattern": "Use one exact event type or trailing *."})
    if source.provider == "shopify" and pattern not in ("*", "shopify.event"):
        raise ValidationError({"event_pattern": "Use * or shopify.event."})
    try:
        conditions = validate_conditions(data["conditions"])
    except ValueError:
        raise ValidationError({"conditions": "Invalid typed routing conditions."}) from None
    if data.get("source_default", False) and (conditions or pattern != "*"):
        raise ValidationError(
            "Default forwarding must be unfiltered; create a separate custom route."
        )
    unchanged_disabled = (
        route is not None and data["is_active"] is False
        and conditions == route.conditions and pattern == route.effective_event_pattern
    )
    if conditions and not unchanged_disabled and not advanced_route_available(source):
        raise PermissionDenied({"conditions": "Advanced routing is unavailable for this source."})
    return pattern, conditions


def _write(route, pattern, conditions):
    route.event_pattern = "" if conditions else pattern
    route.condition_pattern = pattern if conditions else ""
    route.conditions = conditions
    if not conditions:
        route.condition_signature = ""
    route.save()


def _touch(source):
    # Every desired route change and its source revision commit together.
    source.save(update_fields=["updated_at"])


def _guard_last_route(project, source, route):
    if (
        source.uses_go and source.is_active and source.provider != "custom"
        and route.is_active and route.endpoint.is_active
    ):
        # A stored active row is not necessarily a live route: publication also
        # checks typed condition eligibility and the current workspace plan.
        survivors = managed_route_rows(project.pk, [source]).exclude(pk=route.pk)
        if not any(
            managed_route_payload(source, *fields) is not None
            for fields in survivors.values_list(*MANAGED_ROUTE_FIELDS).iterator()
        ):
            raise ValidationError("Pause this source before removing its last active route.")


def _locked_route(request, project, route_id, expected):
    source_id = get_object_or_404(_routes(project).only("source_id"), pk=route_id).source_id
    project, source = _locked_source(project, source_id)
    _authorize_locked(request, project)
    route = get_object_or_404(
        _routes(project).select_for_update(of=("self",)), pk=route_id, source=source,
    )
    if expected != source.updated_at:
        return project, source, None
    _validate_runtime(project, source)
    return project, source, route


def _mutation_response(project, source, route_id, *, route=None, deleted=False, created=False):
    snapshot = _snapshot(project, source)
    acknowledged = snapshot["state"] == ("active" if source.is_active else "paused")
    return Response(
        {
            "id": str(route_id), "source": str(source.pk), "deleted": deleted,
            "route": None if deleted else _route_dict(route),
            "publication": {**snapshot, "acknowledged": acknowledged},
        },
        status=201 if created else (200 if acknowledged else 202),
        headers={"Cache-Control": "private, no-store"},
    )


class IncomingRouteLifecycleCollectionView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = _route_project(request, project_id)
        routes, pagination = route_inventory_page(
            request, _routes(project).select_related("source"),
        )
        return Response(
            {
                "project_id": str(project.pk),
                "routes": [_route_dict(route) for route in routes],
                **pagination,
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(request=RouteLifecycleCreateInput, responses={201: dict})
    def post(self, request, project_id):
        project = _route_project(request, project_id, write=True)
        serializer = RouteLifecycleCreateInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            with transaction.atomic():
                project, source = _locked_source(project, data["source"])
                _authorize_locked(request, project)
                _validate_runtime(project, source, enabling=not data["source_default"])
                endpoint = get_object_or_404(
                    Endpoint.objects.select_for_update(), pk=data["endpoint"], project=project,
                    is_active=True,
                )
                if not data["source_default"]:
                    require_ingress_slot(project, "route")
                pattern, conditions = _desired(source, data)
                route = EventRoute(
                    source=source, endpoint=endpoint, is_source_default=data["source_default"],
                )
                _write(route, pattern, conditions)
                _touch(source)
                route.source = source
        except (IntegrityError, DjangoValidationError):
            raise ValidationError("This route is invalid or already exists.") from None
        return _mutation_response(project, source, route.pk, route=route, created=True)


class IncomingRouteLifecycleDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(request=RouteLifecycleEditInput, responses={200: dict, 202: dict, 409: dict})
    def patch(self, request, project_id, route_id):
        project = _route_project(request, project_id, write=True)
        form = RouteLifecycleEditInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        try:
            with transaction.atomic():
                project, source, route = _locked_route(
                    request, project, route_id, data["expected_revision"],
                )
                if route is None:
                    return Response({"detail": "Routing configuration changed."}, status=409)
                if route.match_path or route.match_value:
                    raise ValidationError("Legacy field selectors must not be overwritten.")
                # Keep association immutable; create a new connection to another source/destination.
                endpoint = get_object_or_404(
                    Endpoint.objects.select_for_update(), pk=route.endpoint_id, project=project,
                )
                route.endpoint = endpoint
                if data["is_active"]:
                    _validate_runtime(project, source, enabling=not route.is_source_default)
                    if not endpoint.is_active:
                        raise ValidationError("Activate the destination before enabling a route.")
                    if not route.is_active and not route.is_source_default:
                        require_ingress_slot(project, "route")
                elif route.is_active:
                    _guard_last_route(project, source, route)
                pattern, conditions = _desired(source, data, route=route)
                if route.is_source_default and (conditions or pattern != "*"):
                    if data["is_active"]:
                        _validate_runtime(project, source, enabling=True)
                        require_ingress_slot(project, "route")
                    route.is_source_default = False
                route.is_active = data["is_active"]
                _write(route, pattern, conditions)
                _touch(source)
                route.source = source
        except (IntegrityError, DjangoValidationError):
            raise ValidationError("This route is invalid or already exists.") from None
        return _mutation_response(project, source, route.pk, route=route)

    @extend_schema(request=RouteLifecycleDeleteInput, responses={200: dict, 202: dict, 409: dict})
    def delete(self, request, project_id, route_id):
        project = _route_project(request, project_id, write=True)
        form = RouteLifecycleDeleteInput(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            project, source, route = _locked_route(
                request, project, route_id, form.validated_data["expected_revision"],
            )
            if route is None:
                return Response({"detail": "Routing configuration changed."}, status=409)
            route.endpoint = get_object_or_404(
                Endpoint.objects.select_for_update(), pk=route.endpoint_id, project=project,
            )
            _guard_last_route(project, source, route)
            route.delete()
            _touch(source)
        return _mutation_response(project, source, route_id, deleted=True)
