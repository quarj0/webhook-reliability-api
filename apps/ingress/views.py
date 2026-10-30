"""Tenant-isolated management endpoints and public signed webhook receiver."""

import uuid

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.generics import (
    ListAPIView,
    ListCreateAPIView,
    RetrieveAPIView,
    RetrieveUpdateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.webhooks.models import Event
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota

from .models import (
    EventRoute,
    IncomingDelivery,
    IncomingMessage,
    IncomingSource,
    ReferenceBinding,
    new_source_secret,
)
from .routing import resolve_destinations
from .serializers import (
    IncomingMessageSerializer,
    IncomingSourceCreateSerializer,
    IncomingSourceSerializer,
    IngressAcceptedSerializer,
    IngressStatsSerializer,
    ReferenceBindingSerializer,
    RotateSigningSecretSerializer,
    RouteSerializer,
)
from .verification import InvalidPayload, InvalidSignature, parse_message, verify_signature


class FanoutLimitExceeded(APIException):
    status_code = 422
    default_detail = "Too many matching destinations for this source."
    default_code = "FANOUT_LIMIT_EXCEEDED"


class IngressThrottle(SimpleRateThrottle):
    scope = "webhook_ingress"

    def get_cache_key(self, request, view):
        # Source and address combined prevent one IP from exhausting global capacity.
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{view.kwargs['source_id']}:{self.get_ident(request)}",
        }


class SourceListCreateView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return IncomingSource.objects.filter(project=self.request.auth.project)

    def get_serializer_class(self):
        if self.request.method == "POST":
            return IncomingSourceCreateSerializer
        return IncomingSourceSerializer

    @extend_schema(request=IncomingSourceCreateSerializer, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, *args, **kwargs):
        serializer = IncomingSourceCreateSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        source = serializer.save()
        data = IncomingSourceSerializer(source).data
        data["ingest_url"] = request.build_absolute_uri(f"/ingest/v1/{source.id}/")
        if source.provider == IncomingSource.Provider.CUSTOM:
            data["signing_secret"] = source.signing_secret
        return Response(data, status=status.HTTP_201_CREATED)


class SourceDetailView(RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = IncomingSourceSerializer
    lookup_field = "id"
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return IncomingSource.objects.filter(project=self.request.auth.project)


class SourceRotateSecretView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=RotateSigningSecretSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request, id):
        source = get_object_or_404(
            IncomingSource, id=id, project=request.auth.project
        )
        serializer = RotateSigningSecretSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        secret = serializer.validated_data.get("signing_secret")
        if not secret and source.provider != IncomingSource.Provider.CUSTOM:
            raise ValidationError({"signing_secret": "Provide the new provider signing secret."})
        source.signing_secret = secret or new_source_secret()
        source.save(update_fields=["signing_secret", "updated_at"])
        data = {"id": str(source.id), "rotated": True}
        if source.provider == IncomingSource.Provider.CUSTOM:
            data["signing_secret"] = source.signing_secret
        return Response(data)


class RouteListCreateView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RouteSerializer

    def get_queryset(self):
        return EventRoute.objects.filter(
            source__project=self.request.auth.project
        ).select_related("source", "endpoint")

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError as exc:
            raise ValidationError({"detail": "This route already exists."}) from exc


class RouteDetailView(RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RouteSerializer
    lookup_field = "id"
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return EventRoute.objects.filter(source__project=self.request.auth.project)


class BindingListCreateView(ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ReferenceBindingSerializer

    def get_queryset(self):
        return ReferenceBinding.objects.filter(source__project=self.request.auth.project)

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError as exc:
            raise ValidationError(
                {"reference": "This source reference is already registered."}
            ) from exc


class BindingDetailView(RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ReferenceBindingSerializer
    lookup_field = "id"

    def get_queryset(self):
        return ReferenceBinding.objects.filter(source__project=self.request.auth.project)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request, id):
        binding = self.get_object()
        binding.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MessageListView(ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = IncomingMessageSerializer

    def get_queryset(self):
        query = IncomingMessage.objects.filter(source__project=self.request.auth.project)
        raw_source = self.request.query_params.get("source")
        if raw_source:
            try:
                source_id = uuid.UUID(raw_source)
            except ValueError as exc:
                raise ValidationError({"source": "Invalid source UUID."}) from exc
            query = query.filter(source_id=source_id)
        return query.prefetch_related("deliveries__event")


class MessageDetailView(RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = IncomingMessageSerializer
    lookup_field = "id"

    def get_queryset(self):
        return IncomingMessage.objects.filter(
            source__project=self.request.auth.project
        ).prefetch_related("deliveries__event")


class IngressStatsView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=IngressStatsSerializer)
    def get(self, request):
        messages = IncomingMessage.objects.filter(source__project=request.auth.project)
        totals = messages.aggregate(
            received=Count("id"),
            unrouted=Count("id", filter=Q(route_count=0)),
        )
        deliveries = IncomingDelivery.objects.filter(
            message__source__project=request.auth.project
        )
        grouped = {
            item["event__status"]: item["total"]
            for item in deliveries.values("event__status").annotate(total=Count("pk"))
        }
        return Response({
            "sources": IncomingSource.objects.filter(project=request.auth.project).count(),
            "received": totals["received"],
            "unrouted": totals["unrouted"],
            "outbound_deliveries": sum(grouped.values()),
            "delivery_statuses": {
                state: grouped.get(state, 0)
                for state in ("delivered", "pending", "delivering", "failed")
            },
        })


class MessageRedispatchView(APIView):
    """Safely dispatch a previously ingested message after bindings/rules change."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: IngressAcceptedSerializer})
    def post(self, request, id):
        with transaction.atomic():
            message = get_object_or_404(
                IncomingMessage.objects.select_for_update().select_related("source"),
                id=id,
                source__project=request.auth.project,
            )
            source = message.source
            if not source.is_active:
                return Response({"detail": "Source is disabled."}, status=409)
            candidates = resolve_destinations(
                source, message.event_type, message.payload, message.reference
            )
            if len(candidates) > settings.WEBHOOK_MAX_FANOUT:
                raise FanoutLimitExceeded()
            already = set(
                IncomingDelivery.objects.filter(message=message).values_list(
                    "event__endpoint_id", flat=True
                )
            )
            new_ids = candidates - already
            for endpoint_id in sorted(new_ids):
                event = Event.objects.create(
                    endpoint_id=endpoint_id,
                    event_type=message.event_type,
                    payload=message.payload,
                    idempotency_key=f"inbound:{message.id}",
                )
                IncomingDelivery.objects.create(message=message, event=event)
                transaction.on_commit(
                    lambda event_id=str(event.id): deliver_event.delay(event_id),
                    robust=True,
                )
            message.route_count += len(new_ids)
            message.save(update_fields=["route_count"])
        return Response({
            "id": str(message.id), "event_type": message.event_type,
            "routed": message.route_count, "duplicate": len(new_ids) == 0,
        })


class IncomingWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [IngressThrottle]

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={200: IngressAcceptedSerializer, 401: OpenApiTypes.OBJECT},
        description="Signed provider webhook ingestion. Configure sources using project API keys.",
    )
    def post(self, request, source_id):
        source = get_object_or_404(
            IncomingSource.objects.select_related("project__account"),
            id=source_id,
            is_active=True,
            project__is_active=True,
            project__account__is_active=True,
        )
        body = request.body
        if len(body) > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
            return Response({"detail": "Payload too large."}, status=413)
        try:
            verify_signature(source, request.headers, body)
        except InvalidSignature:
            return Response({"detail": "Webhook signature rejected."}, status=401)

        try:
            incoming = parse_message(source, request.headers, body)
        except InvalidPayload as exc:
            raise ValidationError({"payload": str(exc)}) from exc

        with transaction.atomic():
            # Unique (source, provider event id) guarantees that duplicates
            # cannot create another fan-out, even with concurrent requests.
            message, created = IncomingMessage.objects.get_or_create(
                source=source,
                external_id=incoming["external_id"],
                defaults={
                    "payload": incoming["payload"],
                    "event_type": incoming["event_type"],
                    "reference": incoming["reference"],
                    "content_hash": incoming["content_hash"],
                },
            )
            if not created:
                if (
                    message.content_hash != incoming["content_hash"]
                    or message.event_type != incoming["event_type"]
                ):
                    return Response(
                        {"detail": "The upstream event ID was reused with different content."},
                        status=409,
                    )
                return Response({
                    "id": str(message.id), "event_type": message.event_type,
                    "routed": message.route_count, "duplicate": True,
                })

            # Meter each distinct upstream event exactly once, regardless of
            # how many destinations receive it (and also when none match).
            consume_event_quota(source.project)
            endpoint_ids = resolve_destinations(
                source, incoming["event_type"], incoming["payload"], incoming["reference"]
            )
            if len(endpoint_ids) > settings.WEBHOOK_MAX_FANOUT:
                raise FanoutLimitExceeded()

            # Delivery state, retries, signing, attempts, and replay remain
            # implemented by the pre-existing project-isolated delivery engine.
            for endpoint_id in sorted(endpoint_ids):
                event = Event.objects.create(
                    endpoint_id=endpoint_id,
                    event_type=incoming["event_type"],
                    payload=incoming["payload"],
                    idempotency_key=f"inbound:{message.id}",
                )
                IncomingDelivery.objects.create(message=message, event=event)
                transaction.on_commit(
                    lambda event_id=str(event.id): deliver_event.delay(event_id),
                    robust=True,
                )
            message.route_count = len(endpoint_ids)
            message.save(update_fields=["route_count"])

        return Response({
            "id": str(message.id), "event_type": message.event_type,
            "routed": message.route_count, "duplicate": False,
        }, status=200)
