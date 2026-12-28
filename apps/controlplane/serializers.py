from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.text import slugify
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.api_keys.scopes import SCOPE_DESCRIPTIONS, issuable_project_scopes
from apps.webhooks.models import APIKey, Project
from apps.webhooks.serializers import UsageMonthlySerializer

from .models import AccountMembership, ControlToken, ProjectSubscription, UserPublicIdentity

User = get_user_model()
USERNAME_MAX_LENGTH = User._meta.get_field("username").max_length


class EmailCodeStartSerializer(serializers.Serializer):
    """Request a one-time email code; workspace name is optional for sign-in."""

    email = serializers.EmailField(max_length=USERNAME_MAX_LENGTH)
    workspace_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True, trim_whitespace=True
    )


class EmailCodeStartResponseSerializer(serializers.Serializer):
    challenge = serializers.UUIDField()
    expires_in = serializers.IntegerField(min_value=1)


class EmailCodeVerifySerializer(serializers.Serializer):
    challenge = serializers.UUIDField()
    code = serializers.CharField(min_length=8, max_length=8, trim_whitespace=True)


class RegistrationSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=USERNAME_MAX_LENGTH)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    account_name = serializers.CharField(max_length=120)
    project_name = serializers.CharField(max_length=120, default="Production")

    def validate_email(self, value: str) -> str:
        email = User.objects.normalize_email(value).lower()
        if User.objects.filter(username__iexact=email).exists():
            raise serializers.ValidationError(
                "An account with this email already exists."
            )
        return email

    def validate(self, attrs):
        candidate_user = User(username=attrs["email"], email=attrs["email"])
        try:
            validate_password(attrs["password"], user=candidate_user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": exc.messages}) from exc
        return attrs

    def validate_account_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Account name is required.")
        return value

    def validate_project_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Project name is required.")
        return value


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=USERNAME_MAX_LENGTH)
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class UserSerializer(serializers.ModelSerializer):
    public_id = serializers.SerializerMethodField()

    class Meta:
        model = User
        # The old numeric field remains for existing Control API clients.
        # Customer-facing dashboard adapters must use only public_id.
        fields = ["id", "public_id", "email", "first_name", "last_name"]

    @extend_schema_field(OpenApiTypes.UUID)
    def get_public_id(self, user):
        return str(UserPublicIdentity.for_user(user))


class AccountMembershipSerializer(serializers.ModelSerializer):
    account_id = serializers.UUIDField(source="account.id", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    account_slug = serializers.CharField(source="account.slug", read_only=True)
    can_create_project = serializers.SerializerMethodField()
    project_allowance = serializers.SerializerMethodField()

    class Meta:
        model = AccountMembership
        fields = [
            "id",
            "account_id",
            "account_name",
            "account_slug",
            "role",
            "can_create_project",
            "project_allowance",
            "created_at",
        ]

    def _project_allowance(self, obj):
        from apps.billing.workspace_entitlements import workspace_project_allowance

        if not hasattr(self, "_project_allowances"):
            self._project_allowances = {}
        if obj.account_id not in self._project_allowances:
            self._project_allowances[obj.account_id] = workspace_project_allowance(obj.account_id)
        return self._project_allowances[obj.account_id]

    def get_can_create_project(self, obj: AccountMembership) -> bool:
        return obj.role in {AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN} and (
            self._project_allowance(obj).can_create
        )

    def get_project_allowance(self, obj: AccountMembership) -> dict:
        return self._project_allowance(obj).as_dict()


class ControlTokenSerializer(serializers.ModelSerializer):
    masked_token = serializers.CharField(read_only=True)

    class Meta:
        model = ControlToken
        fields = [
            "id",
            "name",
            "masked_token",
            "expires_at",
            "last_used_at",
            "created_at",
        ]


class AuthTokenResponseSerializer(serializers.Serializer):
    token = serializers.CharField()
    expires_at = serializers.DateTimeField()
    user = UserSerializer()


class ProjectSubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectSubscription
        fields = [
            "provider",
            "plan_code",
            "status",
            "current_period_end",
            "updated_at",
        ]


class ControlProjectSerializer(serializers.ModelSerializer):
    account_id = serializers.UUIDField(source="account.id", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    role = serializers.SerializerMethodField()
    subscription = ProjectSubscriptionSerializer(read_only=True)
    destination_reachability = serializers.SerializerMethodField()
    destination_live_url_check = serializers.SerializerMethodField()
    destination_reachability_required = serializers.SerializerMethodField()
    event_api_origin = serializers.SerializerMethodField()
    atomic_destination_contract = serializers.SerializerMethodField()
    workspace_plan_features = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "slug",
            "environment",
            "is_active",
            "monthly_event_quota",
            "account_id",
            "account_name",
            "role",
            "subscription",
            "destination_reachability",
            "destination_live_url_check",
            "destination_reachability_required",
            "event_api_origin",
            "atomic_destination_contract",
            "workspace_plan_features",
            "created_at",
        ]

    def get_role(self, obj: Project) -> str | None:
        role_map = self.context.get("role_map", {})
        return role_map.get(str(obj.account_id))

    def get_destination_reachability(self, obj: Project) -> bool:
        from apps.destinations.reachability import legacy_probe_enabled

        return legacy_probe_enabled(obj)

    def get_destination_live_url_check(self, obj: Project) -> bool:
        from apps.destinations.reachability import probe_enabled

        return probe_enabled(obj)

    def get_destination_reachability_required(self, obj: Project) -> bool:
        from apps.destinations.reachability import probe_required

        return probe_required(obj)

    def get_atomic_destination_contract(self, obj: Project) -> bool:
        from apps.destinations.capabilities import atomic_destination_contract_available

        return atomic_destination_contract_available(obj)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_workspace_plan_features(self, obj):
        from apps.billing.plan_policy import commercial_features
        from apps.billing.workspace_entitlements import workspace_plan_features

        by_workspace = self.context.setdefault("plan_features_by_workspace", {})
        if obj.account_id not in by_workspace:
            features = workspace_plan_features(obj.account_id)
            if features and features.get("plan") in {"free", "flex", "team", "custom"}:
                # Commercial inclusion is distinct from resource-specific readiness.
                features["included"] = commercial_features(features["plan"])
            by_workspace[obj.account_id] = features
        return by_workspace[obj.account_id]

    def get_event_api_origin(self, obj: Project) -> str:
        from apps.events.go_history import uses_go_history

        return settings.GO_EVENT_API_ORIGIN if uses_go_history(obj) else ""


class ProjectEnvironmentFilterSerializer(serializers.Serializer):
    environment = serializers.ChoiceField(
        choices=Project.Environment.choices,
        default=Project.Environment.PRODUCTION,
    )


class ProjectCreateSerializer(ProjectEnvironmentFilterSerializer):
    account_id = serializers.UUIDField()
    name = serializers.CharField(max_length=120)
    slug = serializers.SlugField(max_length=80, required=False, allow_blank=True)

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Project name is required.")
        return value

    def validate(self, attrs):
        requested_slug = attrs.get("slug", "").strip()
        attrs["slug"] = requested_slug or slugify(attrs["name"])[:80] or "project"
        return attrs



class ProjectUpdateSerializer(serializers.Serializer):
    """Allow renaming a project and changing its slug, never its tenancy or quota."""

    name = serializers.CharField(max_length=120, required=False, allow_blank=False)
    slug = serializers.SlugField(max_length=80, required=False, allow_blank=False)

    def validate(self, attrs):
        if not isinstance(self.initial_data, dict):
            raise serializers.ValidationError("Expected a JSON object.")
        unknown = set(self.initial_data) - {"name", "slug"}
        if unknown:
            raise serializers.ValidationError(
                {field: "This field cannot be updated." for field in sorted(unknown)}
            )
        if not attrs:
            raise serializers.ValidationError("Specify --name and/or --slug.")
        return attrs


class ControlAPIKeySerializer(serializers.ModelSerializer):
    masked_key = serializers.CharField(read_only=True)
    scopes = serializers.JSONField(read_only=True)

    class Meta:
        model = APIKey
        fields = [
            "id",
            "name",
            "masked_key",
            "scopes",
            "is_active",
            "expires_at",
            "last_used_at",
            "revoked_at",
            "created_at",
        ]


class APIKeyIssueSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    expires_days = serializers.IntegerField(required=False, min_value=1, max_value=3650)
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=tuple(SCOPE_DESCRIPTIONS)),
        required=False, allow_empty=False,
    )

    def validate_scopes(self, value):
        from apps.api_keys.capabilities import requested_scopes_available

        if not issuable_project_scopes(value):
            raise serializers.ValidationError(
                "Only a unique nonempty set of supported project scopes is issuable.",
            )
        if not requested_scopes_available(self.context.get("project"), value):
            raise serializers.ValidationError(
                "Scoped API keys are unavailable until cross-stack authorization is complete.",
                code="scoped_keys_unavailable",
            )
        return sorted(value)

    def validate(self, attrs):
        if (
            not isinstance(self.initial_data, dict)
            or set(self.initial_data) - {"name", "expires_days", "scopes"}
        ):
            raise serializers.ValidationError(
                "Only name, expiration and exact scopes are accepted.",
            )
        return attrs

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("API key name is required.")
        return value


class APIKeyIssuedResponseSerializer(serializers.Serializer):
    api_key = ControlAPIKeySerializer()
    key = serializers.CharField()


class ProjectUsageResponseSerializer(serializers.Serializer):
    allowance = serializers.DictField(read_only=True)
    current = UsageMonthlySerializer()
    allowance = serializers.DictField()
    history = UsageMonthlySerializer(many=True)
    subscription = ProjectSubscriptionSerializer(allow_null=True)
