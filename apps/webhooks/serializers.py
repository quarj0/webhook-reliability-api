import json

from django.conf import settings
from rest_framework import serializers

from .models import Account, DeliveryAttempt, Endpoint, Event, Project, UsageMonthly
from .security import validate_public_webhook_url


class AccountSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = ["id", "name", "slug"]


class ProjectSerializer(serializers.ModelSerializer):
    account = AccountSummarySerializer(read_only=True)

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "slug",
            "is_active",
            "monthly_event_quota",
            "account",
            "created_at",
        ]


class UsageMonthlySerializer(serializers.ModelSerializer):
    event_quota = serializers.IntegerField(
        source="project.monthly_event_quota", allow_null=True
    )
    events_remaining = serializers.SerializerMethodField()

    class Meta:
        model = UsageMonthly
        fields = [
            "period_start",
            "events_ingested",
            "delivery_attempts",
            "events_delivered",
            "events_failed",
            "event_quota",
            "events_remaining",
            "updated_at",
        ]

    def get_events_remaining(self, obj: UsageMonthly) -> int | None:
        quota = obj.project.monthly_event_quota
        if quota is None:
            return None
        return max(quota - obj.events_ingested, 0)


class EndpointSerializer(serializers.ModelSerializer):
    class Meta:
        model = Endpoint
        fields = [
            "id",
            "name",
            "url",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_url(self, value: str) -> str:
        validate_public_webhook_url(value)
        return value


class EndpointCreateSerializer(EndpointSerializer):
    class Meta(EndpointSerializer.Meta):
        fields = [*EndpointSerializer.Meta.fields, "signing_secret"]
        read_only_fields = [*EndpointSerializer.Meta.read_only_fields, "signing_secret"]


class EndpointSecretRotationSerializer(serializers.Serializer):
    endpoint = serializers.UUIDField()
    signing_secret = serializers.CharField()


class DeliveryAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryAttempt
        fields = [
            "attempt_number",
            "status_code",
            "duration_ms",
            "response_body",
            "error",
            "created_at",
        ]


class EventListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = [
            "id",
            "endpoint",
            "replayed_from",
            "event_type",
            "idempotency_key",
            "status",
            "attempt_count",
            "last_error",
            "next_attempt_at",
            "created_at",
            "delivered_at",
        ]


class EventSerializer(serializers.ModelSerializer):
    attempts = DeliveryAttemptSerializer(many=True, read_only=True)

    class Meta:
        model = Event
        fields = [
            "id",
            "endpoint",
            "replayed_from",
            "event_type",
            "payload",
            "idempotency_key",
            "status",
            "attempt_count",
            "last_error",
            "next_attempt_at",
            "created_at",
            "delivered_at",
            "attempts",
        ]
        read_only_fields = [
            "id",
            "replayed_from",
            "idempotency_key",
            "status",
            "attempt_count",
            "last_error",
            "next_attempt_at",
            "created_at",
            "delivered_at",
            "attempts",
        ]


class EventCreateSerializer(serializers.ModelSerializer):
    endpoint = serializers.PrimaryKeyRelatedField(
        queryset=Endpoint.objects.none(),
        error_messages={
            "does_not_exist": (
                "Destination not found or inactive in this API key's project. "
                "Check the destination ID in this project's Destinations page, "
                "or create one and use an API key from the same project."
            ),
            "incorrect_type": "Enter a valid destination UUID.",
        },
    )

    class Meta:
        model = Event
        fields = ["endpoint", "event_type", "payload"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        auth = getattr(request, "auth", None) if request is not None else None
        project = getattr(auth, "project", None)
        if project is not None:
            self.fields["endpoint"].queryset = Endpoint.objects.filter(
                project=project,
                is_active=True,
            )
        else:
            self.fields["endpoint"].queryset = Endpoint.objects.none()

    def validate_payload(self, value):
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
            raise serializers.ValidationError(
                f"Payload exceeds {settings.WEBHOOK_MAX_PAYLOAD_BYTES} bytes."
            )
        return value


class DeliveryStatsEventsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    delivered = serializers.IntegerField()
    failed = serializers.IntegerField()
    pending = serializers.IntegerField()
    success_rate = serializers.FloatField()


class DeliveryStatsSerializer(serializers.Serializer):
    project = serializers.UUIDField()
    events = DeliveryStatsEventsSerializer()
