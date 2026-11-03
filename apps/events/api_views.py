"""Tenant-isolated event history, delivery diagnostics and controlled replay."""

import uuid

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Event
from apps.webhooks.serializers import EventListSerializer, EventSerializer
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota


class EventPagination(PageNumberPagination):
    page_size = 25


class ProjectEventsView(ControlPlaneAuthenticatedView):
    @extend_schema(
        parameters=[
            OpenApiParameter("status", str, required=False),
            OpenApiParameter("event_type", str, required=False),
            OpenApiParameter("endpoint", OpenApiTypes.UUID, required=False),
            OpenApiParameter("page", int, required=False),
        ],
        responses=EventListSerializer(many=True),
    )
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        queryset = Event.objects.select_related("endpoint").filter(
            endpoint__project=project
        )
        state = request.query_params.get("status", "")
        if state:
            if state not in Event.Status.values:
                raise ValidationError({"status": "Invalid delivery status."})
            queryset = queryset.filter(status=state)
        event_type = request.query_params.get("event_type", "").strip()
        if event_type:
            if len(event_type) > 160:
                raise ValidationError({"event_type": "Event type is too long."})
            queryset = queryset.filter(event_type=event_type)
        endpoint = request.query_params.get("endpoint", "")
        if endpoint:
            try:
                endpoint_id = uuid.UUID(endpoint)
            except (ValueError, AttributeError) as exc:
                raise ValidationError(
                    {"endpoint": "Invalid destination UUID."}
                ) from exc
            queryset = queryset.filter(endpoint_id=endpoint_id)
        paginator = EventPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(
            EventListSerializer(page, many=True).data
        )


class ProjectEventDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=EventSerializer)
    def get(self, request, project_id, event_id):
        project, _ = get_project_membership(request.user, project_id)
        event = get_object_or_404(
            Event.objects.select_related("endpoint").prefetch_related("attempts"),
            pk=event_id,
            endpoint__project=project,
        )
        return Response(EventSerializer(event).data)


class ProjectEventReplayView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={201: EventSerializer})
    def post(self, request, project_id, event_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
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
