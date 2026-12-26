from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from apps.billing.destination_capacity import lock_destination_capacity, require_destination_slot

from .allowances import usage_snapshot
from .log_redaction import (
    safe_body,
    safe_headers,
    safe_payload_preview,
    safe_text,
    safe_url,
    safe_value,
)
from .models import Account, APIKey, DeliveryAttempt, Endpoint, Event, Project, UsageMonthly
from .payloads import validate_event_payload, validate_event_type
from .security import validate_public_webhook_url
from .usage import workspace_monthly_used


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
    events_ingested = serializers.SerializerMethodField()
    event_quota = serializers.SerializerMethodField()
    events_remaining = serializers.SerializerMethodField()
    workspace_plan = serializers.SerializerMethodField()
    workspace_monthly_events = serializers.SerializerMethodField()
    allowance_window = serializers.SerializerMethodField()
    plan_events_remaining = serializers.SerializerMethodField()
    flex_credits_remaining = serializers.SerializerMethodField()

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
            "workspace_plan",
            "workspace_monthly_events",
            "allowance_window",
            "plan_events_remaining",
            "flex_credits_remaining",
            "updated_at",
        ]

    def _allowance(self, obj):
        # Allowance fields describe the live entitlement, not a historical
        # subscription snapshot. Calendar-month activity fields remain historical.
        supplied = self.context.get("allowance")
        if supplied is not None:
            return supplied
        if not hasattr(self, "_allowances"):
            self._allowances = {}
        account = obj.project.account_id
        if account not in self._allowances:
            self._allowances[account] = usage_snapshot(obj.project)
        return self._allowances[account]

    def get_events_ingested(self, obj: UsageMonthly) -> int:
        return obj.events_ingested + obj.go_events_ingested

    def get_event_quota(self, obj: UsageMonthly) -> int | None:
        return self._allowance(obj)["event_quota"]

    def get_workspace_plan(self, obj: UsageMonthly) -> str:
        return self._allowance(obj)["effective_plan"]

    def get_workspace_monthly_events(self, obj: UsageMonthly) -> int:
        allowance = self._allowance(obj)
        if obj.period_start.isoformat() == allowance["period_start"]:
            return allowance["workspace_monthly_events"]
        if not hasattr(self, "_monthly_usage"):
            self._monthly_usage = {}
        key = (obj.project.account_id, obj.period_start)
        if key not in self._monthly_usage:
            self._monthly_usage[key] = workspace_monthly_used(*key)
        return self._monthly_usage[key]

    def get_allowance_window(self, obj: UsageMonthly) -> str:
        return self._allowance(obj)["allowance_window"]

    def get_plan_events_remaining(self, obj: UsageMonthly) -> int | None:
        return self._allowance(obj)["events_remaining"]

    def get_flex_credits_remaining(self, obj: UsageMonthly) -> int | None:
        return self._allowance(obj)["flex_credits_remaining"]

    def get_events_remaining(self, obj: UsageMonthly) -> int | None:
        # Preserve the legacy total (plan units plus eligible Flex credits).
        # The split fields above expose the two components without ambiguity.
        allowance = self._allowance(obj)
        credits = allowance["flex_credits_remaining"] or 0
        if allowance["allowance_type"] == "credits":
            return credits
        remaining = allowance["events_remaining"]
        return None if remaining is None else remaining + credits


class EndpointSerializer(serializers.ModelSerializer):
    auto_replay_enabled = serializers.BooleanField(required=False)
    auto_replay_available = serializers.SerializerMethodField()

    class Meta:
        model = Endpoint
        fields = [
            "id",
            "name",
            "url",
            "is_active",
            "signing_protocol",
            "transport",
            "auto_replay_enabled",
            "auto_replay_available",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "signing_protocol", "transport", "created_at", "updated_at"]

    def get_auto_replay_available(self, obj: Endpoint) -> bool:
        return (obj.transport == Endpoint.Transport.HTTP
                and self._auto_replay_available(obj.project))

    @staticmethod
    def _auto_replay_available(project):
        from apps.destinations.auto_replay import eligible_for_auto_replay

        return eligible_for_auto_replay(project)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["auto_replay_enabled"] = data["auto_replay_available"] and data["auto_replay_enabled"]
        if instance.transport == Endpoint.Transport.POLLING:
            data["signing_protocol"] = None
        return data

    def _validate_auto_replay(self, project, validated_data):
        if validated_data.get("auto_replay_enabled") and not self._auto_replay_available(project):
            raise serializers.ValidationError({
                "auto_replay_enabled": (
                    "Automatic replay requires Flex or Team with commissioned Go delivery."
                ),
            })

    def validate(self, attrs):
        if "transport" in self.initial_data and self.initial_data["transport"] != (
            self.instance.transport if self.instance is not None else Endpoint.Transport.HTTP
        ):
            raise serializers.ValidationError({"transport": "Use the polling destination API."})
        if self.instance is not None and self.instance.transport == Endpoint.Transport.POLLING:
            raise serializers.ValidationError({"transport": "Use the polling destination API."})
        if (
            self.instance is not None and "signing_protocol" in self.initial_data
            and self.initial_data["signing_protocol"] != self.instance.signing_protocol
        ):
            raise serializers.ValidationError({
                "signing_protocol": "Create a new destination to change its signing protocol.",
            })
        return attrs

    def _check_delegated_receiver_change(self, endpoint, value):
        if endpoint is None or value == endpoint.url or not isinstance(
            getattr(self.context.get("request"), "auth", None), APIKey
        ):
            return
        from apps.destinations.models import EndpointMTLSCredential
        from apps.ingress.models import EndpointDeliveryContract

        # A project key can change destination URLs but does not possess the
        # separately managed receiver authentication. Redirecting an existing
        # receiver would disclose its bearer/API key or change its mTLS identity.
        # Fail closed even on inconsistent or revoked credential state.
        contracts = EndpointDeliveryContract.objects.filter(endpoint=endpoint)
        if (
            contracts.exclude(auth_mode=EndpointDeliveryContract.Authentication.SIGNED).exists()
            or contracts.exclude(credential_ciphertext="").exists()
            or EndpointMTLSCredential.objects.filter(endpoint=endpoint).exists()
        ):
            raise PermissionDenied(
                "Manage credential-protected receiver URLs through the workspace dashboard."
            )

    def validate_url(self, value: str) -> str:
        # Deny before DNS/reachability probing whenever the existing state is
        # already credential protected. Repeat under the endpoint lock at save.
        self._check_delegated_receiver_change(self.instance, value)
        validate_public_webhook_url(value)
        return value

    @transaction.atomic
    def create(self, validated_data):
        project = validated_data["project"]
        self._validate_auto_replay(project, validated_data)
        if lock_destination_capacity(project) and validated_data.get("is_active", True):
            require_destination_slot(project)
        if validated_data.get("signing_protocol") == Endpoint.SigningProtocol.STANDARD_WEBHOOKS:
            # The existing workspace-capacity lock precedes the project lock.
            # Standard signing is available for every plan after the normal
            # automatic Go handoff and encrypted storage are ready. The epoch
            # is an authority fence, not a project license or manual opt-in.
            # Old Go workers reject the versioned config instead of signing incorrectly.
            current = Project.objects.select_for_update().get(
                pk=project.pk, account_id=project.account_id,
            )
            if not (
                current.django_admission_epoch
                and settings.WEBHOOK_SIGNING_WRITE_MODE == "encrypted"
            ):
                raise serializers.ValidationError({
                    "signing_protocol": "Standard Webhooks requires commissioned Go delivery.",
                })
        return super().create(validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        capacity_enabled = lock_destination_capacity(instance.project)
        # Always reload under the endpoint lock, even with all limits disabled.
        # Otherwise a stale status update can restore an old signing secret or URL.
        current = get_object_or_404(
            Endpoint.objects.select_for_update(), pk=instance.pk, project_id=instance.project_id
        )
        self._check_delegated_receiver_change(current, validated_data.get("url", current.url))
        self._validate_auto_replay(current.project, validated_data)
        if current.auto_replay_enabled and validated_data.get("url", current.url) != current.url:
            current.rotate_auto_replay_epoch()
        if capacity_enabled and not current.is_active and validated_data.get("is_active", False):
            require_destination_slot(current.project)
        return super().update(current, validated_data)


class EndpointCreateSerializer(EndpointSerializer):
    signing_protocol = serializers.ChoiceField(
        choices=Endpoint.SigningProtocol.choices, required=False,
    )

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
            "internal_pre_dispatch_ms",
            "receiver_response_ms",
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


class SafeDeliveryAttemptSerializer(serializers.ModelSerializer):
    """Customer-visible diagnostics; legacy unredacted rows are filtered too."""

    request_url = serializers.SerializerMethodField()
    request_headers = serializers.SerializerMethodField()
    request_body = serializers.SerializerMethodField()
    response_headers = serializers.SerializerMethodField()
    response_body = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()

    class Meta:
        model = DeliveryAttempt
        fields = [
            "attempt_number",
            "status_code",
            "duration_ms",
            "internal_pre_dispatch_ms",
            "receiver_response_ms",
            "created_at",
            "request_method",
            "request_url",
            "request_headers",
            "request_body",
            "response_headers",
            "response_body",
            "error",
        ]

    def get_request_url(self, obj) -> str:
        return safe_url(obj.request_url) if obj.request_url else ""

    def get_request_headers(self, obj) -> dict:
        return safe_headers(obj.request_headers)

    def get_request_body(self, obj) -> str:
        return safe_body(obj.request_body)

    def get_response_headers(self, obj) -> dict:
        return safe_headers(obj.response_headers, response=True)

    def get_response_body(self, obj) -> str:
        return safe_body(obj.response_body)

    def get_error(self, obj) -> str:
        return safe_text(obj.error)


def event_origin(event):
    if event.replayed_from_id:
        return "replay"
    if event.idempotency_key and event.idempotency_key.startswith("inbound:"):
        return "incoming"
    return "api"


class SafeEventListSerializer(serializers.ModelSerializer):
    payload_preview = serializers.SerializerMethodField()
    idempotency_key = serializers.SerializerMethodField()
    last_http_status = serializers.SerializerMethodField()
    last_receiver_response_ms = serializers.SerializerMethodField()
    destination_name = serializers.CharField(source="endpoint.name", read_only=True)
    origin = serializers.SerializerMethodField()
    last_error = serializers.SerializerMethodField()
    api_key_identifier = serializers.SerializerMethodField()
    client_user_agent = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id",
            "endpoint",
            "destination_name",
            "replayed_from",
            "event_type",
            "status",
            "attempt_count",
            "last_error",
            "next_attempt_at",
            "created_at",
            "delivered_at",
            "origin",
            "api_key_name",
            "api_key_identifier",
            "client_user_agent",
            "idempotency_key",
            "last_http_status",
            "last_receiver_response_ms",
            "payload_preview",
        ]

    def get_payload_preview(self, obj) -> str | None:
        if obj.status in {"held_for_credits", "expired_for_credits"}:
            return None
        return safe_payload_preview(obj.payload)

    def get_idempotency_key(self, obj) -> str:
        return safe_text(obj.idempotency_key or "", limit=255)

    def get_last_http_status(self, obj) -> int | None:
        if hasattr(obj, "last_http"):
            return obj.last_http
        latest = max(obj.attempts.all(), key=lambda a: a.attempt_number, default=None)
        return latest.status_code if latest else None

    def get_last_receiver_response_ms(self, obj) -> float | None:
        if hasattr(obj, "last_receiver"):
            return obj.last_receiver
        latest = max(obj.attempts.all(), key=lambda a: a.attempt_number, default=None)
        return latest.receiver_response_ms if latest else None

    def get_origin(self, obj) -> str:
        return event_origin(obj)

    def get_last_error(self, obj) -> str:
        return safe_text(obj.last_error)

    def get_api_key_identifier(self, obj) -> str:
        return ("whrk_" + obj.api_key_prefix + "_…") if obj.api_key_prefix else ""

    def get_client_user_agent(self, obj) -> str:
        return safe_text(obj.client_user_agent, limit=240)


class SafeEventDetailSerializer(SafeEventListSerializer):
    payload = serializers.SerializerMethodField()
    endpoint_url = serializers.SerializerMethodField()
    attempts = SafeDeliveryAttemptSerializer(many=True, read_only=True)
    inbound = serializers.SerializerMethodField()

    class Meta(SafeEventListSerializer.Meta):
        fields = [
            *SafeEventListSerializer.Meta.fields,
            "payload",
            "endpoint_url",
            "attempts",
            "inbound",
        ]

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_payload(self, obj) -> object:
        return safe_value(obj.payload)

    def get_endpoint_url(self, obj) -> str:
        return safe_url(obj.endpoint.url)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_inbound(self, obj) -> dict | None:
        try:
            relation = obj.inbound_delivery
        except Event.inbound_delivery.RelatedObjectDoesNotExist:
            return None
        message = relation.message
        return {
            "message_id": str(message.id),
            "source_name": safe_text(message.source.name, limit=120),
            "provider": message.source.provider,
            "received_at": message.created_at,
            "route_count": message.route_count,
        }


class SafeEventDetailResponseSerializer(SafeEventDetailSerializer):
    """Control-plane response schema, including explicit unavailable payloads."""

    payload = serializers.JSONField(required=False, allow_null=True)
    payload_available = serializers.BooleanField(required=False)
    payload_unavailable_reason = serializers.ChoiceField(
        choices=("stored_payload_budget", "unsupported_numeric_representation"), required=False,
    )

    class Meta(SafeEventDetailSerializer.Meta):
        fields = [
            *SafeEventDetailSerializer.Meta.fields,
            "payload_available",
            "payload_unavailable_reason",
        ]


class EventCreateSerializer(serializers.ModelSerializer):
    event_type = serializers.CharField(max_length=160, validators=[validate_event_type])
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
        return validate_event_payload(value)


class DeliveryStatsEventsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    delivered = serializers.IntegerField()
    failed = serializers.IntegerField()
    pending = serializers.IntegerField()
    success_rate = serializers.FloatField()


class DeliveryStatsSerializer(serializers.Serializer):
    project = serializers.UUIDField()
    events = DeliveryStatsEventsSerializer()


class DeliveryWindowMetricsWindowSerializer(serializers.Serializer):
    days = serializers.IntegerField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    timezone = serializers.CharField()


class DeliveryWindowMetricsEventsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    delivered = serializers.IntegerField()
    failed = serializers.IntegerField()
    pending = serializers.IntegerField()
    recovered_after_retry = serializers.IntegerField()
    terminal_success_rate = serializers.FloatField(allow_null=True)


class DeliveryWindowMetricsAttemptsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    succeeded = serializers.IntegerField()
    not_succeeded = serializers.IntegerField()
    with_duration = serializers.IntegerField()
    mean_duration_ms = serializers.FloatField(allow_null=True)
    mean_internal_pre_dispatch_ms = serializers.FloatField(allow_null=True)
    mean_receiver_response_ms = serializers.FloatField(allow_null=True)
    with_receiver_response = serializers.IntegerField()


class DeliveryWindowMetricsNotesSerializer(serializers.Serializer):
    event_cohort = serializers.CharField()
    attempt_scope = serializers.CharField()
    terminal_success_rate = serializers.CharField()
    billing = serializers.CharField()
    queue_scope = serializers.CharField()


class DeliveryQueueMetricsSerializer(serializers.Serializer):
    pending = serializers.IntegerField()
    due_pending = serializers.IntegerField()
    scheduled_pending = serializers.IntegerField()
    delivering = serializers.IntegerField()
    active_leases = serializers.IntegerField()
    expired_leases = serializers.IntegerField()
    blocked_credentials = serializers.IntegerField()
    oldest_pending_age_seconds = serializers.FloatField(allow_null=True)
    oldest_due_wait_seconds = serializers.FloatField(allow_null=True)
    oldest_expired_lease_age_seconds = serializers.FloatField(allow_null=True)


class DeliveryWindowMetricsSerializer(serializers.Serializer):
    project = serializers.UUIDField()
    window = DeliveryWindowMetricsWindowSerializer()
    events = DeliveryWindowMetricsEventsSerializer()
    attempts = DeliveryWindowMetricsAttemptsSerializer()
    queue = DeliveryQueueMetricsSerializer()
    notes = DeliveryWindowMetricsNotesSerializer()
