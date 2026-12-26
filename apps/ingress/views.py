"""Tenant-isolated management endpoints and public signed webhook receiver."""

import uuid
from collections.abc import Mapping

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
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

from apps.billing.reference_capacity import get_or_create_binding
from apps.billing.workspace_entitlements import lock_workspace
from apps.events.delivery_plane import require_django_delivery
from apps.webhooks.intake_transaction import bounded_intake_transaction
from apps.webhooks.models import Endpoint, Event
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota

from .models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingDelivery,
    IncomingMessage,
    IncomingReceipt,
    IncomingRouteReceipt,
    IncomingSource,
    ReferenceBinding,
    new_source_secret,
)
from .routing import resolve_destinations
from .serializers import (
    EndpointDeliveryContractSerializer,
    IncomingMessageSerializer,
    IncomingSourceCreateSerializer,
    IncomingSourceSerializer,
    IngressAcceptedSerializer,
    IngressStatsSerializer,
    ReferenceBindingSerializer,
    RotateSigningSecretSerializer,
    RouteSerializer,
)
from .verification import (
    InvalidPayload,
    InvalidSignature,
    parse_message,
    verify_signature,
)


class IngressEnabledMixin:
    def initial(self, request, *args, **kwargs):
        if not settings.WEBHOOK_INGRESS_ENABLED:
            raise Http404("Not found.")
        return super().initial(request, *args, **kwargs)


class FanoutLimitExceeded(APIException):
    status_code = 422
    default_detail = "Too many matching destinations for this source."
    default_code = "FANOUT_LIMIT_EXCEEDED"


class IngressIPThrottle(SimpleRateThrottle):
    scope = "webhook_ingress_ip"

    def get_cache_key(self, request, view):
        addr = request.META.get("REMOTE_ADDR") or "unknown"
        return self.cache_format % {"scope": self.scope, "ident": addr}


class IngressThrottle(SimpleRateThrottle):
    scope = "webhook_ingress"

    def get_cache_key(self, request, view):
        # Source and address combined prevent one IP from exhausting global capacity.
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{view.kwargs['source_id']}:{request.META.get('REMOTE_ADDR', 'unknown')}",
        }


class SourceListCreateView(IngressEnabledMixin, ListCreateAPIView):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return IncomingSource.objects.filter(project=self.request.auth.project)

    def get_serializer_class(self):
        if self.request.method == "POST":
            return IncomingSourceCreateSerializer
        return IncomingSourceSerializer

    @extend_schema(
        request=IncomingSourceCreateSerializer, responses={201: OpenApiTypes.OBJECT}
    )
    def post(self, request, *args, **kwargs):
        serializer = IncomingSourceCreateSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        source = serializer.save()
        data = IncomingSourceSerializer(source).data
        data["ingest_url"] = request.build_absolute_uri(f"/ingest/v1/{source.id}/")
        if source.provider == IncomingSource.Provider.CUSTOM:
            data["signing_secret"] = source.get_signing_secret()
        return Response(data, status=status.HTTP_201_CREATED)


class SourceDetailView(IngressEnabledMixin, RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = IncomingSourceSerializer
    lookup_field = "id"
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return IncomingSource.objects.filter(project=self.request.auth.project)


class SourceRotateSecretView(IngressEnabledMixin, APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=RotateSigningSecretSerializer, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request, id):
        source = get_object_or_404(IncomingSource, id=id, project=request.auth.project)
        serializer = RotateSigningSecretSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        secret = serializer.validated_data.get("signing_secret")
        if source.provider == IncomingSource.Provider.CUSTOM and secret:
            raise ValidationError(
                {
                    "signing_secret": "Custom signing secrets are generated by Hookstride."
                }
            )
        if not secret and source.provider != IncomingSource.Provider.CUSTOM:
            raise ValidationError(
                {"signing_secret": "Provide the new provider signing secret."}
            )
        source.signing_secret = secret or new_source_secret()
        source.save(update_fields=["signing_secret", "updated_at"])
        data = {"id": str(source.id), "rotated": True}
        if source.provider == IncomingSource.Provider.CUSTOM:
            data["signing_secret"] = source.get_signing_secret()
        return Response(data)


class RouteListCreateView(IngressEnabledMixin, ListCreateAPIView):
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


class RouteDetailView(IngressEnabledMixin, RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RouteSerializer
    lookup_field = "id"
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return EventRoute.objects.filter(source__project=self.request.auth.project)


class BindingListCreateView(IngressEnabledMixin, ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ReferenceBindingSerializer

    def get_queryset(self):
        return ReferenceBinding.objects.filter(
            source__project=self.request.auth.project
        )

    def post(self, request, *args, **kwargs):
        # Calling the same reference-binding request twice is safe: backends
        # can retry on network errors without failing their order workflow.
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        attrs = serializer.validated_data
        if attrs["source"].uses_go:
            return Response(
                {"detail": "Use the v2 binding API for Go reference routing."},
                status=status.HTTP_409_CONFLICT,
            )
        with transaction.atomic():
            binding, created = get_or_create_binding(
                source=attrs["source"],
                reference=attrs["reference"],
                defaults={"endpoint": attrs["endpoint"]},
            )
            if binding.endpoint_id != attrs["endpoint"].id:
                return Response(
                    {"detail": "Reference is assigned to a different destination."},
                    status=409,
                )
        result = ReferenceBindingSerializer(binding)
        return Response(
            result.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class BindingDetailView(IngressEnabledMixin, RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ReferenceBindingSerializer
    lookup_field = "id"

    def get_queryset(self):
        return ReferenceBinding.objects.filter(
            source__project=self.request.auth.project
        )

    @extend_schema(request=None, responses={204: None})
    def delete(self, request, id):
        binding = self.get_object()
        if binding.source.uses_go:
            return Response(
                {"detail": "Pause the source to stop routing. Go bindings cannot be deleted here."},
                status=status.HTTP_409_CONFLICT,
            )
        binding.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MessageListView(IngressEnabledMixin, ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = IncomingMessageSerializer

    def get_queryset(self):
        query = IncomingMessage.objects.filter(
            source__project=self.request.auth.project
        )
        raw_source = self.request.query_params.get("source")
        if raw_source:
            try:
                source_id = uuid.UUID(raw_source)
            except ValueError as exc:
                raise ValidationError({"source": "Invalid source UUID."}) from exc
            query = query.filter(source_id=source_id)
        return query.prefetch_related("deliveries__event")


class MessageDetailView(IngressEnabledMixin, RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = IncomingMessageSerializer
    lookup_field = "id"

    def get_queryset(self):
        return IncomingMessage.objects.filter(
            source__project=self.request.auth.project
        ).prefetch_related("deliveries__event")


class IngressStatsView(IngressEnabledMixin, APIView):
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
        return Response(
            {
                "sources": IncomingSource.objects.filter(
                    project=request.auth.project
                ).count(),
                "received": totals["received"],
                "unrouted": totals["unrouted"],
                "outbound_deliveries": sum(grouped.values()),
                "delivery_statuses": {
                    state: grouped.get(state, 0)
                    for state in ("delivered", "pending", "delivering", "failed")
                },
            }
        )


class MessageRedispatchView(IngressEnabledMixin, APIView):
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
            require_django_delivery(source.project_id)
            if source.uses_go:
                raise Http404
            if not source.is_active:
                return Response({"detail": "Source is disabled."}, status=409)
            candidates = resolve_destinations(
                source, message.event_type, message.payload, message.reference
            )
            if len(candidates) > settings.WEBHOOK_MAX_FANOUT:
                raise FanoutLimitExceeded()
            already = set(
                IncomingRouteReceipt.objects.filter(message=message).values_list(
                    "endpoint_id", flat=True
                )
            )
            new_ids = candidates - already
            for endpoint_id in sorted(new_ids):
                IncomingRouteReceipt.objects.create(
                    message=message, endpoint_id=endpoint_id
                )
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
            IncomingReceipt.objects.filter(
                source=source, external_id=message.external_id
            ).update(route_count=message.route_count)
        return Response(
            {
                "id": str(message.id),
                "event_type": message.event_type,
                "routed": message.route_count,
                "duplicate": len(new_ids) == 0,
            }
        )


class IncomingWebhookView(IngressEnabledMixin, APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [IngressThrottle, IngressIPThrottle]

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
        if source.uses_go:
            raise Http404
        if (request.content_type or "").split(";", 1)[
            0
        ].strip().lower() != "application/json":
            return Response({"detail": "JSON content type required."}, status=415)
        try:
            declared_size = int(request.META.get("CONTENT_LENGTH") or "0")
        except ValueError:
            return Response({"detail": "Invalid content length."}, status=400)
        if declared_size > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
            return Response({"detail": "Payload too large."}, status=413)
        try:
            body = request.body
        except RequestDataTooBig:
            return Response({"detail": "Payload too large."}, status=413)
        if len(body) > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
            return Response({"detail": "Payload too large."}, status=413)
        try:
            verify_signature(source, request.headers, body)
        except InvalidSignature:
            return Response({"detail": "Webhook signature rejected."}, status=401)

        try:
            incoming = parse_message(source, request.headers, body)
        except InvalidPayload:
            raise ValidationError({"payload": "Invalid webhook payload."}) from None

        with bounded_intake_transaction():
            require_django_delivery(source.project_id)
            # Acquire the workspace before the source, matching lifecycle and
            # quota admission lock order. A pause or secret rotation which won
            # the lock must invalidate the previously verified request.
            lock_workspace(source.project.account_id, require_active=True)
            source = get_object_or_404(
                IncomingSource.objects.select_for_update(of=("self",))
                .select_related("project__account"),
                pk=source.pk, project_id=source.project_id, is_active=True,
                project__is_active=True, project__account__is_active=True,
                updated_at=source.updated_at,
            )
            if source.uses_go:
                raise Http404
            # Unique (source, provider event id) guarantees that duplicates
            # cannot create another fan-out, even with concurrent requests.
            # Payload-free tombstones prevent duplicate fan-out after old
            # IncomingMessage payloads have been removed by retention cleanup.
            receipt, first = IncomingReceipt.objects.get_or_create(
                source=source,
                external_id=incoming["external_id"],
                defaults={
                    "content_hash": incoming["content_hash"],
                    "original_message_id": uuid.uuid4(),
                },
            )
            if not first:
                if receipt.content_hash != incoming["content_hash"]:
                    return Response(
                        {
                            "detail": "The upstream event ID was reused with different content."
                        },
                        status=409,
                    )
                return Response(
                    {
                        "id": str(receipt.original_message_id),
                        "event_type": incoming["event_type"],
                        "routed": receipt.route_count,
                        "duplicate": True,
                    }
                )
            message = IncomingMessage.objects.create(
                id=receipt.original_message_id,
                source=source,
                external_id=incoming["external_id"],
                payload=incoming["payload"],
                event_type=incoming["event_type"],
                reference=incoming["reference"],
                content_hash=incoming["content_hash"],
            )

            # Meter each distinct upstream event exactly once, regardless of
            # how many destinations receive it (and also when none match).
            consume_event_quota(source.project)
            endpoint_ids = resolve_destinations(
                source,
                incoming["event_type"],
                incoming["payload"],
                incoming["reference"],
            )
            if len(endpoint_ids) > settings.WEBHOOK_MAX_FANOUT:
                raise FanoutLimitExceeded()

            # Delivery state, retries, signing, attempts, and replay remain
            # implemented by the pre-existing project-isolated delivery engine.
            for endpoint_id in sorted(endpoint_ids):
                IncomingRouteReceipt.objects.create(
                    message=message, endpoint_id=endpoint_id
                )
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
            receipt.route_count = len(endpoint_ids)
            receipt.save(update_fields=["route_count"])

            from .local_forwarding import enqueue_verified_message

            enqueue_verified_message(message)

        return Response(
            {
                "id": str(message.id),
                "event_type": message.event_type,
                "routed": message.route_count,
                "duplicate": False,
            },
            status=200,
        )


class EndpointDeliveryContractView(IngressEnabledMixin, APIView):
    """Project-scoped destination format/auth contract; never return credentials."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=EndpointDeliveryContractSerializer)
    def get(self, request, id):
        endpoint = get_object_or_404(Endpoint, id=id, project=request.auth.project)
        contract = EndpointDeliveryContract.objects.filter(endpoint=endpoint).first()
        contract = contract or EndpointDeliveryContract(endpoint=endpoint)
        return Response(EndpointDeliveryContractSerializer(contract).data)

    @extend_schema(
        request=EndpointDeliveryContractSerializer,
        responses={200: EndpointDeliveryContractSerializer},
    )
    def put(self, request, id):
        if request.auth.scopes is not None and (
            not isinstance(request.data, Mapping)
            or not request.data
            or request.data.keys() - {"payload_format", "field_map"}
        ):
            raise PermissionDenied({
                "detail": "Transformation keys can change the payload format and field map only.",
                "code": "API_KEY_SCOPE_REQUIRED",
            })
        with transaction.atomic():
            endpoint = get_object_or_404(
                Endpoint.objects.select_for_update(),
                id=id,
                project=request.auth.project,
            )
            contract = EndpointDeliveryContract.objects.filter(
                endpoint=endpoint
            ).first()
            serializer = EndpointDeliveryContractSerializer(
                instance=contract, data=request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            serializer.save(endpoint=endpoint)
        return Response(EndpointDeliveryContractSerializer(serializer.instance).data)

    @extend_schema(
        request=EndpointDeliveryContractSerializer,
        responses={200: EndpointDeliveryContractSerializer},
    )
    def patch(self, request, id):
        return self.put(request, id)
