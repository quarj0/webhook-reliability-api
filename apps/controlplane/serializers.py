from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.text import slugify
from rest_framework import serializers

from apps.webhooks.models import APIKey, Project
from apps.webhooks.serializers import UsageMonthlySerializer

from .models import AccountMembership, ControlToken, ProjectSubscription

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
    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name"]


class AccountMembershipSerializer(serializers.ModelSerializer):
    account_id = serializers.UUIDField(source="account.id", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    account_slug = serializers.CharField(source="account.slug", read_only=True)
    can_create_project = serializers.SerializerMethodField()

    class Meta:
        model = AccountMembership
        fields = [
            "id",
            "account_id",
            "account_name",
            "account_slug",
            "role",
            "can_create_project",
            "created_at",
        ]

    def get_can_create_project(self, obj: AccountMembership) -> bool:
        from apps.projects.creation import can_add_project

        return obj.role in {AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN} and (
            can_add_project(obj.account_id)
        )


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
    # Old dashboard builds treat this field as "require a passing check".
    destination_reachability = serializers.BooleanField(read_only=True, default=False)
    destination_live_url_check = serializers.SerializerMethodField()
    destination_reachability_required = serializers.BooleanField(read_only=True, default=False)

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "slug",
            "is_active",
            "monthly_event_quota",
            "account_id",
            "account_name",
            "role",
            "subscription",
            "destination_reachability",
            "destination_live_url_check",
            "destination_reachability_required",
            "created_at",
        ]

    def get_destination_live_url_check(self, obj: Project) -> bool:
        return bool(settings.WEBHOOK_EGRESS_PROXY)

    def get_role(self, obj: Project) -> str | None:
        role_map = self.context.get("role_map", {})
        return role_map.get(str(obj.account_id))


class ProjectCreateSerializer(serializers.Serializer):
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

    class Meta:
        model = APIKey
        fields = [
            "id",
            "name",
            "masked_key",
            "is_active",
            "expires_at",
            "last_used_at",
            "revoked_at",
            "created_at",
        ]


class APIKeyIssueSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    expires_days = serializers.IntegerField(required=False, min_value=1, max_value=3650)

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
    history = UsageMonthlySerializer(many=True)
    subscription = ProjectSubscriptionSerializer(allow_null=True)
