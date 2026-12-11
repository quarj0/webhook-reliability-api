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

from apps.billing.workspace_entitlements import lock_workspace

from .acceptance_receipts import active_receipts, compact_receipt, payload_digest
from .intake_transaction import bounded_intake_transaction
from .log_redaction import safe_text
from .models import Endpoint, Event, Project
from .payloads import validate_event_payload, validate_event_type
from .tasks import deliver_event
from .usage import consume_event_quota


class FanoutDeliverySerializer(serializers.Serializer):
    endpoint = serializers.UUIDField()
    event_type = serializers.CharField(max_length=160, validators=[validate_event_type])
    payload = serializers.JSONField()

    def validate_payload(self, value):
        return validate_event_payload(value)


class EventFanoutSerializer(serializers.Serializer):
    # Original shared-event contract stays supported for existing callers.
    endpoints = serializers.ListField(
        child=serializers.UUIDField(), required=False, min_length=2
    )
    event_type = serializers.CharField(
        max_length=160, required=False, validators=[validate_event_type]
    )
    payload = serializers.JSONField(required=False)
    # Alternative: one event_type and payload per destination, with no
    # positional matching between parallel arrays.
    deliveries = FanoutDeliverySerializer(many=True, required=False)

    def validate(self, attrs):
        specified = "deliveries" in attrs
        legacy_fields = ("endpoints", "event_type", "payload")
        if specified:
            if any(field in attrs for field in legacy_fields):
                raise serializers.ValidationError(
                    "Use deliveries or endpoints/event_type/payload, not both."
                )
            rows = attrs["deliveries"]
        else:
            if any(field not in attrs for field in legacy_fields):
                raise serializers.ValidationError(
                    "Provide endpoints, event_type and payload together."
                )
            validate_event_payload(attrs["payload"])
            rows = [
                {
                    "endpoint": endpoint,
                    "event_type": attrs["event_type"],
                    "payload": attrs["payload"],
                }
                for endpoint in attrs["endpoints"]
            ]

        if len(rows) < 2:
            raise serializers.ValidationError(
                "Provide at least two destination deliveries."
            )
        if len(rows) > settings.WEBHOOK_MAX_FANOUT:
            raise serializers.ValidationError("Too many destinations.")
        ids = [row["endpoint"] for row in rows]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Destination IDs must be unique.")
        attrs["normalized_deliveries"] = rows
        return attrs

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
        deliveries = {
            row["endpoint"]: row for row in data["normalized_deliveries"]
        }
        requested_ids = set(deliveries)
        project = request.auth.project

        with bounded_intake_transaction():
            # Lock the owning project before reading/creating events. This also
            # serializes concurrent retries with the same project key.
            lock_workspace(project.account_id)
            project = Project.objects.select_for_update(no_key=True).get(pk=project.pk)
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
            retired = list(active_receipts(project.pk, stored_key).order_by("destination_id"))
            if existing or retired:
                if (
                    ({event.endpoint_id for event in existing}
                     | {receipt.destination_id for receipt in retired}) != requested_ids
                    or any(
                        receipt.payload_digest != payload_digest(
                            deliveries[receipt.destination_id]["event_type"],
                            deliveries[receipt.destination_id]["payload"],
                        )
                        for receipt in retired
                    )
                    or any(
                        event.event_type != deliveries[event.endpoint_id]["event_type"]
                        or event.payload != deliveries[event.endpoint_id]["payload"]
                        for event in existing
                    )
                ):
                    return Response({
                        "detail": (
                            "Idempotency-Key was used with different data "
                            "or destinations."
                        ),
                        "code": "IDEMPOTENCY_KEY_CONFLICT",
                    }, status=status.HTTP_409_CONFLICT)
                events = existing
                created = False
            else:
                # Pre-check all endpoints above, then charge one existing event
                # unit per destination. A quota/credit failure rolls back all
                # inserts and reservations in this transaction.
                consume_event_quota(project, quantity=len(targets))
                events = []
                for endpoint in sorted(targets, key=lambda item: str(item.pk)):
                    event = Event.objects.create(
                        endpoint=endpoint,
                        idempotency_key=stored_key,
                        event_type=deliveries[endpoint.id]["event_type"],
                        payload=deliveries[endpoint.id]["payload"],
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

        records = [
            {
                "id": str(event.id),
                "endpoint": str(event.endpoint_id),
                "event_type": event.event_type,
                "status": event.status,
            }
            for event in events
        ]
        records.extend(compact_receipt(receipt) for receipt in retired)
        records.sort(key=lambda item: item["endpoint"])
        return Response({
            "duplicate": not created,
            "routed": len(records),
            "events": records,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
