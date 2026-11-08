"""Bounded, project-isolated outbound multi-destination submission.

An outbound fan-out creates one normal Event per receiving destination, so
the existing per-event quota, signing, retry, and audit behavior is preserved.
The request is atomic; it never silently accepts a subset of recipients.
"""

import hashlib

from django.conf import settings
from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .log_redaction import safe_text
from .models import Endpoint, Event, Project
from .tasks import deliver_event
from .usage import consume_event_quota


class EventFanoutSerializer(serializers.Serializer):
    endpoints = serializers.ListField(
        child=serializers.UUIDField(), min_length=2, allow_empty=False
    )
    event_type = serializers.CharField(max_length=160)
    payload = serializers.JSONField()

    def validate_endpoints(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Destination IDs must be unique.")
        if len(value) > settings.WEBHOOK_MAX_FANOUT:
            raise serializers.ValidationError("Too many destinations.")
        return value

    def validate_payload(self, value):
        # Exactly the same payload size ceiling as the existing event API.
        import json

        raw = json.dumps(
            value, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(raw) > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
            raise serializers.ValidationError("Event payload is too large.")
        return value


class EventFanoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=EventFanoutSerializer,
        responses={200: OpenApiTypes.OBJECT, 201: OpenApiTypes.OBJECT},
        parameters=[
            OpenApiParameter(
                "Idempotency-Key", str,
                location=OpenApiParameter.HEADER, required=True,
                description="Required. Unique to this project and destination set.",
            ),
        ],
    )
    def post(self, request):
        serializer = EventFanoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        original_key = request.headers.get("Idempotency-Key", "").strip()
        if not original_key or len(original_key) > 255:
            raise ValidationError({
                "Idempotency-Key": "Provide a key of 1-255 characters."
            })
        # Separate fan-out requests from ordinary single-event idempotency.
        stored_key = "fanout:" + hashlib.sha256(
            original_key.encode("utf-8")
        ).hexdigest()
        requested_ids = set(data["endpoints"])
        project = request.auth.project

        with transaction.atomic():
            # Lock the owning project before reading/creating events. This also
            # serializes concurrent retries with the same project key.
            project = Project.objects.select_for_update().get(pk=project.pk)
            targets = list(Endpoint.objects.filter(
                id__in=requested_ids, project=project, is_active=True
            ))
            if len(targets) != len(requested_ids):
                raise ValidationError({
                    "endpoints": "A destination is missing, inactive or inaccessible."
                })

            existing = list(
                Event.objects.filter(
                    endpoint__project=project, idempotency_key=stored_key
                ).order_by("endpoint_id")
            )
            if existing:
                if (
                    {event.endpoint_id for event in existing} != requested_ids
                    or any(
                        event.event_type != data["event_type"]
                        or event.payload != data["payload"]
                        for event in existing
                    )
                ):
                    return Response({
                        "detail": "Idempotency-Key was used with different data or destinations.",
                        "code": "IDEMPOTENCY_KEY_CONFLICT",
                    }, status=status.HTTP_409_CONFLICT)
                events = existing
                created = False
            else:
                # Pre-check all endpoints above, then charge one existing event
                # unit per destination. A quota/credit failure rolls back all
                # inserts and reservations in this transaction.
                events = []
                for endpoint in sorted(targets, key=lambda item: str(item.pk)):
                    consume_event_quota(project)
                    event = Event.objects.create(
                        endpoint=endpoint,
                        idempotency_key=stored_key,
                        event_type=data["event_type"],
                        payload=data["payload"],
                        api_key_name=getattr(request.auth, "name", ""),
                        api_key_prefix=getattr(request.auth, "prefix", ""),
                        client_user_agent=safe_text(
                            request.headers.get("User-Agent", ""), limit=240
                        ),
                    )
                    events.append(event)
                    transaction.on_commit(
                        lambda event_id=str(event.id): deliver_event.delay(event_id),
                        robust=True,
                    )
                created = True

        return Response({
            "duplicate": not created,
            "routed": len(events),
            "events": [
                {
                    "id": str(event.id),
                    "endpoint": str(event.endpoint_id),
                    "status": event.status,
                }
                for event in events
            ],
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
