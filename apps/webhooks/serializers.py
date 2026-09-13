from rest_framework import serializers

from .models import DeliveryAttempt, Endpoint, Event
from .security import validate_public_webhook_url


class EndpointSerializer(serializers.ModelSerializer):
    class Meta:
        model = Endpoint
        fields = [
            "id",
            "name",
            "url",
            "signing_secret",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "signing_secret", "created_at", "updated_at"]

    def validate_url(self, value: str) -> str:
        validate_public_webhook_url(value)
        return value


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


class EventSerializer(serializers.ModelSerializer):
    attempts = DeliveryAttemptSerializer(many=True, read_only=True)

    class Meta:
        model = Event
        fields = [
            "id",
            "endpoint",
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
    class Meta:
        model = Event
        fields = ["endpoint", "event_type", "payload"]
