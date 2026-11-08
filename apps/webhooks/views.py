import uuid
from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.generics import (
    ListCreateAPIView,
    RetrieveAPIView,
    RetrieveUpdateAPIView,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .log_redaction import safe_text
from .models import DeliveryAttempt, Endpoint, Event, generate_signing_secret
from .serializers import (
    DeliveryStatsSerializer,
    DeliveryWindowMetricsSerializer,
    EndpointCreateSerializer,
    EndpointSecretRotationSerializer,
    EndpointSerializer,
    EventCreateSerializer,
    EventListSerializer,
    EventSerializer,
    ProjectSerializer,
    UsageMonthlySerializer,
)
from .tasks import deliver_event
from .usage import consume_event_quota, get_current_usage


class ProjectDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ProjectSerializer)
    def get(self, request):
        return Response(ProjectSerializer(request.auth.project).data)


class UsageView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UsageMonthlySerializer)
    def get(self, request):
        usage = get_current_usage(request.auth.project)
        return Response(UsageMonthlySerializer(usage).data)


class EndpointListCreateView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Endpoint.objects.filter(project=self.request.auth.project)

    def get_serializer_class(self):
        if self.request.method == "POST":
            return EndpointCreateSerializer
        return EndpointSerializer

    def perform_create(self, serializer):
        serializer.save(project=self.request.auth.project)


class EndpointDetailView(RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = EndpointSerializer
    lookup_field = "id"
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return Endpoint.objects.filter(project=self.request.auth.project)


class EndpointRotateSecretView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses=EndpointSecretRotationSerializer)
    def post(self, request, id):
        endpoint = get_object_or_404(
            Endpoint,
            id=id,
            project=request.auth.project,
        )
        endpoint.signing_secret = generate_signing_secret()
        endpoint.save(update_fields=["signing_secret", "updated_at"])
        return Response(
            {
                "endpoint": str(endpoint.id),
                "signing_secret": endpoint.signing_secret,
            }
        )


@extend_schema_view(
    get=extend_schema(
        parameters=[
            OpenApiParameter("status", str, description="Filter by event status."),
            OpenApiParameter(
                "event_type", str, description="Filter by exact event type."
            ),
            OpenApiParameter(
                "endpoint",
                OpenApiTypes.UUID,
                description="Filter by endpoint UUID.",
            ),
        ]
    ),
    post=extend_schema(
        parameters=[
            OpenApiParameter(
                "Idempotency-Key",
                str,
                location=OpenApiParameter.HEADER,
                required=False,
                description="Deduplicates event ingestion for an endpoint.",
            )
        ]
    ),
)
class EventListView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        queryset = Event.objects.select_related("endpoint", "replayed_from").filter(
            endpoint__project=self.request.auth.project
        )

        event_status = self.request.query_params.get("status")
        if event_status:
            valid_statuses = {choice for choice, _ in Event.Status.choices}
            if event_status not in valid_statuses:
                raise ValidationError({"status": "Invalid event status."})
            queryset = queryset.filter(status=event_status)

        event_type = self.request.query_params.get("event_type")
        if event_type:
            queryset = queryset.filter(event_type=event_type)

        endpoint_id = self.request.query_params.get("endpoint")
        if endpoint_id:
            try:
                endpoint_uuid = uuid.UUID(endpoint_id)
            except (ValueError, AttributeError) as exc:
                raise ValidationError({"endpoint": "Invalid endpoint UUID."}) from exc
            queryset = queryset.filter(endpoint_id=endpoint_uuid)

        return queryset

    def get_serializer_class(self):
        if self.request.method == "POST":
            return EventCreateSerializer
        return EventListSerializer

    def create(self, request, *args, **kwargs):
        serializer = EventCreateSerializer(
            data=request.data,
            context=self.get_serializer_context(),
        )
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        idempotency_key = request.headers.get("Idempotency-Key", "").strip() or None
        if idempotency_key and len(idempotency_key) > 255:
            return Response(
                {"detail": "Idempotency-Key must be 255 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            if idempotency_key:
                event, created = Event.objects.get_or_create(
                    endpoint=validated["endpoint"],
                    idempotency_key=idempotency_key,
                    defaults={
                        "event_type": validated["event_type"],
                        "payload": validated["payload"],
                        "api_key_name": getattr(request.auth, "name", ""),
                        "api_key_prefix": getattr(request.auth, "prefix", ""),
                        "client_user_agent": safe_text(
                            request.headers.get("User-Agent", ""), limit=240
                        ),
                    },
                )
                if not created and (
                    event.event_type != validated["event_type"]
                    or event.payload != validated["payload"]
                ):
                    return Response(
                        {
                            "detail": "Idempotency-Key was already used with different data.",
                            "code": "IDEMPOTENCY_KEY_CONFLICT",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
            else:
                event = Event.objects.create(
                    **validated,
                    api_key_name=getattr(request.auth, "name", ""),
                    api_key_prefix=getattr(request.auth, "prefix", ""),
                    client_user_agent=safe_text(
                        request.headers.get("User-Agent", ""), limit=240
                    ),
                )
                created = True

            if created:
                consume_event_quota(request.auth.project)
                transaction.on_commit(
                    lambda: deliver_event.delay(str(event.id)),
                    robust=True,
                )

        output = EventSerializer(event, context={"request": request})
        return Response(
            output.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class EventDetailView(RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = EventSerializer
    lookup_field = "id"

    def get_queryset(self):
        return (
            Event.objects.select_related("endpoint", "replayed_from")
            .prefetch_related("attempts")
            .filter(endpoint__project=self.request.auth.project)
        )


class EventReplayView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={201: EventSerializer})
    def post(self, request, id):
        source = get_object_or_404(
            Event.objects.select_related("endpoint"),
            id=id,
            endpoint__project=request.auth.project,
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
            consume_event_quota(request.auth.project)
            replay = Event.objects.create(
                endpoint=source.endpoint,
                replayed_from=source,
                event_type=source.event_type,
                payload=source.payload,
            )
            transaction.on_commit(
                lambda: deliver_event.delay(str(replay.id)),
                robust=True,
            )

        return Response(
            EventSerializer(replay, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class DeliveryStatsView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=DeliveryStatsSerializer)
    def get(self, request):
        events = Event.objects.filter(endpoint__project=request.auth.project)
        total = events.count()
        delivered = events.filter(status=Event.Status.DELIVERED).count()
        failed = events.filter(status=Event.Status.FAILED).count()
        pending = events.filter(
            status__in=[Event.Status.PENDING, Event.Status.DELIVERING]
        ).count()
        success_rate = round((delivered / total) * 100, 2) if total else 0.0
        return Response(
            {
                "project": str(request.auth.project_id),
                "events": {
                    "total": total,
                    "delivered": delivered,
                    "failed": failed,
                    "pending": pending,
                    "success_rate": success_rate,
                },
            }
        )


class DeliveryWindowMetricsView(APIView):
    """Read-only project-scoped delivery outcomes for bounded UTC windows.

    Counts accepted events in the window. Attempt statistics cover all attempts
    belonging to those events, so retries never become new accepted events.
    This endpoint does not modify metering or expose payloads/recipient URLs.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "days",
                int,
                description="Rolling window in days (1, 7, or 30; default 7).",
            )
        ],
        responses=DeliveryWindowMetricsSerializer,
    )
    def get(self, request):
        raw_days = request.query_params.get("days", "7")
        if raw_days not in {"1", "7", "30"}:
            return Response(
                {"days": ["Choose a window of 1, 7, or 30 days."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        days = int(raw_days)
        now = timezone.now()
        since = now - timedelta(days=days)
        events = Event.objects.filter(
            endpoint__project=request.auth.project,
            created_at__gte=since,
            created_at__lte=now,
        )
        counts = events.aggregate(
            total=Count("id"),
            delivered=Count("id", filter=Q(status=Event.Status.DELIVERED)),
            failed=Count("id", filter=Q(status=Event.Status.FAILED)),
            pending=Count(
                "id",
                filter=Q(status__in=[Event.Status.PENDING, Event.Status.DELIVERING]),
            ),
            recovered_after_retry=Count(
                "id",
                filter=Q(status=Event.Status.DELIVERED, attempt_count__gt=1),
            ),
        )
        attempts = DeliveryAttempt.objects.filter(event__in=events)
        attempt_stats = attempts.aggregate(
            total=Count("id"),
            succeeded=Count(
                "id",
                filter=Q(status_code__gte=200, status_code__lt=300),
            ),
            timed=Count("id", filter=Q(duration_ms__isnull=False)),
            mean_duration_ms=Avg("duration_ms"),
        )
        terminal = counts["delivered"] + counts["failed"]
        return Response({
            "project": str(request.auth.project_id),
            "window": {
                "days": days,
                "start": since,
                "end": now,
                "timezone": "UTC",
            },
            "events": {
                **counts,
                "terminal_success_rate": (
                    round(100 * counts["delivered"] / terminal, 2)
                    if terminal else None
                ),
            },
            "attempts": {
                "total": attempt_stats["total"],
                "succeeded": attempt_stats["succeeded"],
                "not_succeeded": (
                    attempt_stats["total"] - attempt_stats["succeeded"]
                ),
                "with_duration": attempt_stats["timed"],
                "mean_duration_ms": (
                    round(attempt_stats["mean_duration_ms"], 2)
                    if attempt_stats["mean_duration_ms"] is not None else None
                ),
            },
            "notes": {
                "event_cohort": "Events accepted during the rolling UTC window.",
                "attempt_scope": "Attempts for the selected event cohort, including retries.",
                "terminal_success_rate": (
                    "Delivered / (delivered + terminally failed); "
                    "pending events are excluded."
                ),
                "billing": "Read-only measurements; not a billing allowance counter.",
            },
        })
