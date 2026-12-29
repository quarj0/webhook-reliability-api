"""Tenant-isolated event history, delivery diagnostics and controlled replay."""

import csv
import uuid
from datetime import UTC, datetime, time, timedelta

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.billing.workspace_entitlements import effective_resource_plan, require_plan_feature
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.events import go_history
from apps.events.dashboard_v3_scope import revalidate_scope
from apps.webhooks.actionable_dlq import actionable_failure
from apps.webhooks.metrics import ALLOWED_METRIC_WINDOWS, delivery_window_snapshot
from apps.webhooks.models import Event, Project
from apps.webhooks.serializers import (
    EventSerializer,
    SafeEventDetailSerializer,
    SafeEventListSerializer,
)
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota


class EventPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def _filtered_events(request, project):
    """A single bounded filter contract shared by table, CSV and JSON export."""
    query = Event.objects.select_related("endpoint").filter(endpoint__project=project)
    state = request.query_params.get("status", "")
    if state:
        if state not in Event.Status.values:
            raise ValidationError({"status": "Invalid delivery status."})
        query = query.filter(status=state)
    event_type = request.query_params.get("event_type", "").strip()
    if event_type:
        if len(event_type) > 160:
            raise ValidationError({"event_type": "Event type is too long."})
        query = query.filter(event_type=event_type)
    endpoint = request.query_params.get("endpoint", "")
    if endpoint:
        try:
            endpoint_id = uuid.UUID(endpoint)
        except (ValueError, AttributeError) as exc:
            raise ValidationError({"endpoint": "Invalid destination UUID."}) from exc
        query = query.filter(endpoint_id=endpoint_id)
    origin = request.query_params.get("origin", "")
    if origin:
        if origin not in {"api", "incoming", "replay"}:
            raise ValidationError({"origin": "Unknown source type."})
        if origin == "replay":
            query = query.filter(replayed_from__isnull=False)
        elif origin == "incoming":
            query = query.filter(
                replayed_from__isnull=True, idempotency_key__startswith="inbound:"
            )
        else:
            query = query.filter(replayed_from__isnull=True).exclude(
                idempotency_key__startswith="inbound:"
            )
    source_id = request.query_params.get("source_id", "")
    if source_id:
        try:
            source_id = uuid.UUID(source_id)
        except (ValueError, AttributeError) as exc:
            raise ValidationError({"source_id": "Invalid source UUID."}) from exc
        query = query.filter(inbound_delivery__message__source_id=source_id)
    code = request.query_params.get("http_status", "")
    if code:
        if not code.isascii() or not code.isdecimal() or not 100 <= int(code) <= 599:
            raise ValidationError(
                {"http_status": "Use an HTTP status between 100 and 599."}
            )
        query = query.filter(attempts__status_code=int(code)).distinct()
    idempotency_key = request.query_params.get("idempotency_key", "")
    if idempotency_key:
        if len(idempotency_key) > 255 or "\x00" in idempotency_key:
            raise ValidationError({"idempotency_key": "Invalid idempotency key."})
        query = query.filter(idempotency_key=idempotency_key)
    q = request.query_params.get("q", "").strip()
    if q:
        if len(q) > 120 or "\x00" in q:
            raise ValidationError({"q": "Invalid event search."})
        try:
            event_id = uuid.UUID(q)
        except ValueError:
            query = query.filter(
                Q(event_type__icontains=q)
                | Q(endpoint__name__icontains=q)
                | Q(idempotency_key=q)
            )
        else:
            query = query.filter(
                Q(id=event_id) | Q(idempotency_key=q)
                | Q(endpoint_id=event_id) | Q(inbound_delivery__message__source_id=event_id)
            )
    for key, lookup in (("from_date", "gte"), ("to_date", "lt")):
        raw = request.query_params.get(key, "")
        if raw:
            parsed = parse_date(raw)
            if parsed is None:
                raise ValidationError({key: "Use YYYY-MM-DD."})
            instant = datetime.combine(parsed, time.min, tzinfo=UTC)
            if key == "to_date":
                instant += timedelta(days=1)
            query = query.filter(**{"created_at__" + lookup: instant})
    return query.order_by("-created_at")


class ProjectEventsView(ControlPlaneAuthenticatedView):
    @extend_schema(
        parameters=[
            OpenApiParameter(key, str, required=False)
            for key in (
                "status",
                "event_type",
                "endpoint",
                "origin",
                "source_id",
                "http_status",
                "idempotency_key",
                "q",
                "from_date",
                "to_date",
                "page",
                "page_size",
                "queue",
            )
        ],
        responses=SafeEventListSerializer(many=True),
    )
    def get(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        paginator = EventPagination()
        queue = request.query_params.getlist("queue")
        if request.path.startswith("/control/v2/") and queue:
            if queue != ["dead-letter"] or project.environment != Project.Environment.PRODUCTION:
                raise ValidationError("Choose the Production actionable dead-letter queue.")
            if (set(request.query_params) - {"queue", "page", "page_size"}
                    or any(len(request.query_params.getlist(k)) != 1
                           for k in request.query_params)):
                raise ValidationError("The actionable queue accepts only pagination.")
            if go_history.uses_go_history(project):
                data = go_history.dead_letter_page(
                    request, project, paginator.get_page_size(request),
                )
                revalidate_scope(request, project, member)
                return Response(data, headers={"Cache-Control": "private, no-store"})
            queryset = _filtered_events(request, project).filter(actionable_failure(project))
            page = paginator.paginate_queryset(queryset, request, view=self)
            response = paginator.get_paginated_response(
                SafeEventListSerializer(page, many=True).data,
            )
            response.data["queue"] = "dead-letter"
            for item in response.data["results"]:
                item["transport"] = "http"
            revalidate_scope(request, project, member)
            response["Cache-Control"] = "private, no-store"
            return response
        if go_history.uses_go_history(project):
            page_size = paginator.get_page_size(request)
            return Response(go_history.event_page(request, project, page_size))
        queryset = _filtered_events(request, project)
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(
            SafeEventListSerializer(page, many=True).data
        )


class ProjectEventDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=SafeEventDetailSerializer)
    def get(self, request, project_id, event_id):
        project, _ = get_project_membership(request.user, project_id)
        if go_history.uses_go_history(project):
            return Response(go_history.event_detail(project, event_id))
        event = get_object_or_404(
            Event.objects.select_related(
                "endpoint",
                "inbound_delivery__message__source",
            ).prefetch_related("attempts"),
            pk=event_id,
            endpoint__project=project,
        )
        return Response(SafeEventDetailSerializer(event).data)


def _csv_safe(value):
    text = str(value or "")
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


class ProjectEventExportView(ControlPlaneAuthenticatedView):
    """Export the exact filtered project; CSV summaries or redacted JSON details."""

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        fmt = request.query_params.get("export_type", "csv")
        if fmt not in {"csv", "json"}:
            raise ValidationError({"export_type": "Choose csv or json."})
        limit = 200 if fmt == "json" else 2000
        if go_history.uses_go_history(project):
            records, truncated = go_history.event_export(request, project, fmt, limit)
        else:
            queryset = _filtered_events(request, project)
            serializer = SafeEventListSerializer
            if fmt == "json":
                queryset = queryset.select_related(
                    "inbound_delivery__message__source",
                ).prefetch_related("attempts")
                serializer = SafeEventDetailSerializer
            events = list(queryset[: limit + 1])
            truncated = len(events) > limit
            records = serializer(events[:limit], many=True).data
        if not records:
            response = Response(
                {
                    "detail": "No events match the selected filters. Nothing to export.",
                    "code": "NO_EVENTS_TO_EXPORT",
                },
                status=status.HTTP_404_NOT_FOUND,
            )
            response["Cache-Control"] = "private, no-store"
            return response
        if fmt == "json":
            response = JsonResponse(
                {
                    "results": records,
                    "truncated": truncated,
                    "limit": limit,
                }
            )
        else:
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            writer = csv.writer(response)
            writer.writerow(
                [
                    "event_id",
                    "event_type",
                    "origin",
                    "destination",
                    "status",
                    "attempts",
                    "api_key",
                    "created_at",
                    "last_error",
                ]
            )
            for event in records:
                writer.writerow(
                    [
                        _csv_safe(event["id"]),
                        _csv_safe(event["event_type"]),
                        event["origin"],
                        _csv_safe(event["destination_name"]),
                        event["status"],
                        event["attempt_count"],
                        _csv_safe(event["api_key_identifier"]),
                        event["created_at"],
                        _csv_safe(event["last_error"]),
                    ]
                )
            response["X-Hookstride-Export-Truncated"] = str(truncated).lower()
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Disposition"] = (
            "attachment; filename=hookstride-activity." + fmt
        )
        return response


class ProjectEventReplayView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={201: EventSerializer})
    def post(self, request, project_id, event_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        if go_history.uses_go_history(project):
            raise go_history.GoHistoryReadOnly
        source = get_object_or_404(
            Event.objects.select_related("endpoint"),
            pk=event_id,
            endpoint__project=project,
        )
        if source.status not in {Event.Status.DELIVERED, Event.Status.FAILED}:
            return Response(
                {
                    "detail": "Only delivered or failed events can be replayed.",
                    "code": "EVENT_NOT_REPLAYABLE",
                },
                status=status.HTTP_409_CONFLICT,
            )
        with transaction.atomic():
            consume_event_quota(project)
            replay = Event.objects.create(
                endpoint=source.endpoint,
                replayed_from=source,
                event_type=source.event_type,
                payload=source.payload,
            )
            transaction.on_commit(
                lambda: deliver_event.delay(str(replay.id)), robust=True
            )
        return Response(EventSerializer(replay).data, status=status.HTTP_201_CREATED)


class ProjectDeliveryStatsView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        if go_history.uses_go_history(project):
            return Response(go_history.delivery_stats(project))
        events = Event.objects.filter(endpoint__project=project)
        total = events.count()
        delivered = events.filter(status=Event.Status.DELIVERED).count()
        failed = events.filter(status=Event.Status.FAILED).count()
        pending = events.filter(
            status__in=[Event.Status.PENDING, Event.Status.DELIVERING]
        ).count()
        return Response(
            {
                "project": str(project.pk),
                "events": {
                    "total": total,
                    "delivered": delivered,
                    "failed": failed,
                    "pending": pending,
                    "success_rate": round(delivered / total * 100, 2) if total else 0.0,
                },
            }
        )


class ProjectDeliveryWindowMetricsView(ControlPlaneAuthenticatedView):
    """Read-only metrics restricted to the authenticated workspace membership."""

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "days", int,
                description="Rolling UTC window: 1, 7 or 30 days (default 7).",
            ),
        ],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        raw_days = request.query_params.get("days", "7")
        if raw_days not in ALLOWED_METRIC_WINDOWS:
            return Response(
                {"days": ["Choose a window of 1, 7, or 30 days."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (request.path.startswith("/control/v2/") and project.django_admission_epoch
                and project.environment == Project.Environment.PRODUCTION):
            if (set(request.query_params) - {"days"}
                    or len(request.query_params.getlist("days")) > 1):
                raise ValidationError("Invalid dashboard metrics filters.")
            if raw_days == "30" and effective_resource_plan(project.account_id) != "team":
                raise PermissionDenied("Advanced analytics requires Team.")
            data = go_history.delivery_metrics_v3(project, raw_days)
            current, _ = revalidate_scope(request, project, member)
            if raw_days == "30" and effective_resource_plan(current.account_id) != "team":
                raise PermissionDenied("Advanced analytics requires Team.")
            return Response(data, headers={"Cache-Control": "private, no-store"})
        if raw_days == "30":
            require_plan_feature(project, "advanced_analytics")
        if go_history.uses_go_history(project):
            return Response(go_history.delivery_metrics(project, raw_days))
        return Response(delivery_window_snapshot(project=project, days=int(raw_days)))
