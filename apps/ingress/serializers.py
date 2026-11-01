"""Strict project-scoped serializers for reusable webhook infrastructure."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.webhooks.models import Endpoint

from .delivery_contracts import InvalidDeliveryContract, validate_field_map
from .models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingMessage,
    IncomingSource,
    ReferenceBinding,
    new_source_secret,
)
from .verification import valid_event_pattern, valid_match_path


class IncomingSourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = IncomingSource
        fields = [
            "id", "name", "provider", "routing", "reference_path",
            "is_active", "created_at", "updated_at"
        ]
        read_only_fields = ["id", "provider", "created_at", "updated_at"]

    def validate_reference_path(self, value):
        if value and not valid_match_path(value):
            raise serializers.ValidationError(
                "Use a simple dotted JSON field path, such as order.id."
            )
        return value


class IncomingSourceCreateSerializer(IncomingSourceSerializer):
    signing_secret = serializers.CharField(
        max_length=255, required=False, write_only=True, trim_whitespace=False
    )

    class Meta(IncomingSourceSerializer.Meta):
        fields = [*IncomingSourceSerializer.Meta.fields, "signing_secret"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        # Stripe creates a whsec_ signing secret only after the destination
        # URL is registered. Permit a disabled source to reserve its URL first.
        if attrs["provider"] not in {
            IncomingSource.Provider.CUSTOM, IncomingSource.Provider.STRIPE
        } and not attrs.get("signing_secret"):
            raise serializers.ValidationError(
                {"signing_secret": "A provider signing secret is required."}
            )
        if (attrs["provider"] == IncomingSource.Provider.STRIPE
                and attrs.get("signing_secret")
                and not attrs["signing_secret"].startswith("whsec_")):
            raise serializers.ValidationError(
                {"signing_secret": "Stripe webhook signing secrets start with whsec_."}
            )
        return attrs

    def create(self, validated_data):
        project = self.context["request"].auth.project
        secret = validated_data.pop("signing_secret", None)
        if validated_data["provider"] == IncomingSource.Provider.STRIPE and not secret:
            # An unconfigured Stripe source must never accept inbound events.
            validated_data["is_active"] = False
        return IncomingSource.objects.create(
            project=project,
            signing_secret=secret or new_source_secret(),
            **validated_data,
        )


class RouteSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventRoute
        fields = [
            "id", "source", "endpoint", "event_pattern", "match_path",
            "match_value", "is_active", "created_at",
        ]
        read_only_fields = ["id", "created_at"]
        # The DB unique constraint includes optional fields. DRF's automatic
        # UniqueTogetherValidator otherwise treats optional selectors as required.
        validators = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        project = getattr(getattr(request, "auth", None), "project", None)
        self.fields["source"].queryset = (
            IncomingSource.objects.filter(project=project)
            if project
            else IncomingSource.objects.none()
        )
        self.fields["endpoint"].queryset = (
            Endpoint.objects.filter(project=project) if project else Endpoint.objects.none()
        )

    def validate(self, attrs):
        source = attrs.get("source") or getattr(self.instance, "source", None)
        endpoint = attrs.get("endpoint") or getattr(self.instance, "endpoint", None)
        if source and endpoint and source.project_id != endpoint.project_id:
            raise serializers.ValidationError(
                "Source and endpoint must belong to the same project."
            )
        if source and source.routing != IncomingSource.Routing.RULES:
            raise serializers.ValidationError("Source uses reference routing, not rules.")
        pattern = attrs.get("event_pattern", getattr(self.instance, "event_pattern", "*"))
        if not valid_event_pattern(pattern):
            raise serializers.ValidationError({"event_pattern": "Use an exact type or trailing *."})
        path = attrs.get("match_path", getattr(self.instance, "match_path", ""))
        value = attrs.get("match_value", getattr(self.instance, "match_value", ""))
        if bool(path) != bool(value):
            raise serializers.ValidationError(
                {"match_path": "Both match_path and match_value are required together."}
            )
        if path and not valid_match_path(path):
            raise serializers.ValidationError({"match_path": "Use simple dotted JSON field names."})
        return attrs


class ReferenceBindingSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReferenceBinding
        fields = ["id", "source", "endpoint", "reference", "created_at"]
        read_only_fields = ["id", "created_at"]
        # Retries are idempotent in the view; uniqueness conflicts return 409 there.
        validators = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        project = getattr(getattr(request, "auth", None), "project", None)
        self.fields["source"].queryset = (
            IncomingSource.objects.filter(project=project)
            if project
            else IncomingSource.objects.none()
        )
        self.fields["endpoint"].queryset = (
            Endpoint.objects.filter(project=project) if project else Endpoint.objects.none()
        )

    def validate(self, attrs):
        if attrs["source"].project_id != attrs["endpoint"].project_id:
            raise serializers.ValidationError(
                "Source and endpoint must belong to the same project."
            )
        if attrs["source"].routing != IncomingSource.Routing.REFERENCE:
            raise serializers.ValidationError("Source does not use reference bindings.")
        return attrs


class IncomingDeliverySerializer(serializers.Serializer):
    event_id = serializers.UUIDField(source="event.id", read_only=True)
    endpoint_id = serializers.UUIDField(source="event.endpoint_id", read_only=True)
    status = serializers.CharField(source="event.status", read_only=True)
    attempt_count = serializers.IntegerField(source="event.attempt_count", read_only=True)
    next_attempt_at = serializers.DateTimeField(
        source="event.next_attempt_at", read_only=True, allow_null=True
    )


class IncomingMessageSerializer(serializers.ModelSerializer):
    deliveries = IncomingDeliverySerializer(many=True, read_only=True)

    class Meta:
        model = IncomingMessage
        fields = [
            "id", "source", "external_id", "event_type", "reference",
            "route_count", "created_at", "deliveries",
        ]


class RotateSigningSecretSerializer(serializers.Serializer):
    signing_secret = serializers.CharField(
        max_length=255, trim_whitespace=False, required=False
    )


class IngressAcceptedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    event_type = serializers.CharField()
    routed = serializers.IntegerField()
    duplicate = serializers.BooleanField()


class IngressStatusCountsSerializer(serializers.Serializer):
    delivered = serializers.IntegerField()
    pending = serializers.IntegerField()
    delivering = serializers.IntegerField()
    failed = serializers.IntegerField()


class IngressStatsSerializer(serializers.Serializer):
    sources = serializers.IntegerField()
    received = serializers.IntegerField()
    unrouted = serializers.IntegerField()
    outbound_deliveries = serializers.IntegerField()
    delivery_statuses = IngressStatusCountsSerializer()


class EndpointDeliveryContractSerializer(serializers.ModelSerializer):
    credential = serializers.CharField(
        required=False, write_only=True, trim_whitespace=False, allow_blank=True, max_length=512
    )
    credential_configured = serializers.SerializerMethodField()

    class Meta:
        model = EndpointDeliveryContract
        fields = [
            "endpoint", "payload_format", "field_map", "auth_mode",
            "credential", "credential_configured", "updated_at",
        ]
        read_only_fields = ["endpoint", "credential_configured", "updated_at"]

    def validate_credential(self, value):
        if value and any(not 33 <= ord(character) <= 126 for character in value):
            raise serializers.ValidationError(
                "Use an ASCII token without whitespace or control characters."
            )
        return value

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_credential_configured(self, obj: EndpointDeliveryContract) -> bool:
        return bool(obj.credential_ciphertext)

    def validate_field_map(self, value):
        if not value:
            return {}
        try:
            return validate_field_map(value)
        except InvalidDeliveryContract as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate(self, attrs):
        mode = attrs.get(
            "payload_format", getattr(self.instance, "payload_format", "envelope")
        )
        mapping = attrs.get("field_map", getattr(self.instance, "field_map", {}))
        if mode == EndpointDeliveryContract.Format.MAPPED and not mapping:
            raise serializers.ValidationError({"field_map": "Provide a JSON field map."})
        auth = attrs.get(
            "auth_mode", getattr(self.instance, "auth_mode", "signed")
        )
        current = bool(
            self.instance and self.instance.credential_ciphertext
        )
        credential = attrs.get("credential", "")
        if auth != EndpointDeliveryContract.Authentication.SIGNED and not (
            credential or current
        ):
            raise serializers.ValidationError(
                {"credential": "Provide the destination's authentication token."}
            )
        return attrs

    def create(self, validated_data):
        credential = validated_data.pop("credential", "")
        contract = EndpointDeliveryContract(**validated_data)
        if contract.auth_mode != EndpointDeliveryContract.Authentication.SIGNED:
            contract.set_credential(credential)
        contract.save()
        return contract

    def update(self, instance, validated_data):
        credential = validated_data.pop("credential", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if instance.auth_mode == EndpointDeliveryContract.Authentication.SIGNED:
            instance.credential_ciphertext = ""
        elif credential:
            instance.set_credential(credential)
        instance.save()
        return instance
