import uuid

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

from apps.api_keys.scopes import key_allows_scope
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import ExternalConsumerIdentity
from apps.events.delivery_plane import require_django_delivery

from .acceptance_receipts import active_receipts, compact_receipt, payload_digest
from .allowances import usage_snapshot
from .intake_transaction import bounded_intake_transaction
from .log_redaction import safe_text
from .metrics import ALLOWED_METRIC_WINDOWS, delivery_window_snapshot
from .models import Endpoint, Event, generate_signing_secret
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


def event_acceptance_response(event, api_key, *, created, replay=False):
    """A submission receipt is not permission to read delivery history."""
    # RapidAPI has its own authenticated, project-bound consumer identity;
    # it does not use project API keys or their scope vocabulary.
    if isinstance(api_key, ExternalConsumerIdentity):
        return EventSerializer(event).data
    scopes = getattr(api_key, "scopes", [])
    if key_allows_scope(scopes, "events:read") or (created and not replay):
        return EventSerializer(event).data
    return {
        "id": str(event.id),
        "endpoint": str(event.endpoint_id),
        "event_type": event.event_type,
        "status": event.status,
    }


class ProjectDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ProjectSerializer)
    def get(self, request):
        return Response(ProjectSerializer(request.auth.project).data)


class UsageView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UsageMonthlySerializer)
    def get(self, request):
        project = request.auth.project
        usage = get_current_usage(project)
        allowance = usage_snapshot(project, current=usage)
        return Response(UsageMonthlySerializer(usage, context={"allowance": allowance}).data)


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

        with bounded_intake_transaction():
            lock_workspace(request.auth.project.account_id, require_active=True)
            if idempotency_key:
                receipt = active_receipts(request.auth.project.pk, idempotency_key).filter(
                    destination_id=validated["endpoint"].pk,
                ).first()
                if receipt:
                    if receipt.payload_digest != payload_digest(
                        validated["event_type"], validated["payload"],
                    ):
                        return Response({
                            "detail": "Idempotency-Key was already used with different data.",
                            "code": "IDEMPOTENCY_KEY_CONFLICT",
                        }, status=status.HTTP_409_CONFLICT)
                    return Response(compact_receipt(receipt), status=status.HTTP_200_OK)
                existing = Event.objects.filter(
                    endpoint=validated["endpoint"], idempotency_key=idempotency_key,
                ).first()
                if existing is None:
                    require_django_delivery(request.auth.project.pk)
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
                require_django_delivery(request.auth.project.pk)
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

        return Response(
            event_acceptance_response(event, request.auth, created=created),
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

        with bounded_intake_transaction():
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
            event_acceptance_response(replay, request.auth, created=True, replay=True),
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
        if raw_days not in ALLOWED_METRIC_WINDOWS:
            return Response(
                {"days": ["Choose a window of 1, 7, or 30 days."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            delivery_window_snapshot(project=request.auth.project, days=int(raw_days))
        )
