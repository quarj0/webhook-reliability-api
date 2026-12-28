"""security API controllers for the Hookstride Control API."""

from django.contrib.auth import authenticate
from django.db import transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.base import (
    ControlPlaneAuthenticatedView,
    User,
    _auth_payload,
    _issue_control_token,
)
from apps.controlplane.models import AccountMembership, ControlToken
from apps.controlplane.serializers import (
    AccountMembershipSerializer,
    AuthTokenResponseSerializer,
    LoginSerializer,
    RegistrationSerializer,
    UserSerializer,
)
from apps.controlplane.throttling import ControlAuthRateThrottle
from apps.workspaces.services import register_account


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ControlAuthRateThrottle]

    @extend_schema(
        request=RegistrationSerializer, responses={201: AuthTokenResponseSerializer}
    )
    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            user = register_account(data)
            token, raw_token = _issue_control_token(
                user, request=request, login_method=ControlToken.LoginMethod.PASSWORD,
            )

        return Response(
            _auth_payload(user, token, raw_token),
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ControlAuthRateThrottle]

    @extend_schema(
        request=LoginSerializer, responses={200: AuthTokenResponseSerializer}
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = User.objects.normalize_email(serializer.validated_data["email"]).lower()
        user = authenticate(
            request=request,
            username=email,
            password=serializer.validated_data["password"],
        )
        if user is None or not user.is_active:
            raise AuthenticationFailed("Invalid email or password.")

        token, raw_token = _issue_control_token(
            user, request=request, login_method=ControlToken.LoginMethod.PASSWORD,
        )
        return Response(_auth_payload(user, token, raw_token))


class LogoutView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        request.auth.revoke()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProfileNameInput(serializers.Serializer):
    """The dashboard edits one display name, not login or workspace identity."""

    full_name = serializers.CharField(max_length=301)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) != {"full_name"}:
            raise serializers.ValidationError({"full_name": "Provide the full name only."})
        value = data["full_name"]
        if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise serializers.ValidationError({"full_name": "Enter a printable name."})
        return super().to_internal_value(data)

    def validate_full_name(self, value):
        parts = value.split()
        first_name = parts[0] if parts else ""
        last_name = " ".join(parts[1:])
        if not first_name or (
            len(first_name) > User._meta.get_field("first_name").max_length
            or len(last_name) > User._meta.get_field("last_name").max_length
        ):
            raise serializers.ValidationError("The display name is too long or empty.")
        return first_name, last_name


class AccountProfileSerializer(UserSerializer):
    date_joined = serializers.DateTimeField(read_only=True)
    authentication_method = serializers.SerializerMethodField()

    class Meta(UserSerializer.Meta):
        fields = [*UserSerializer.Meta.fields, "date_joined", "authentication_method"]

    @extend_schema_field(
        serializers.ChoiceField(choices=ControlToken.LoginMethod.choices, allow_null=True),
    )
    def get_authentication_method(self, user):
        token = self.context["token"]
        if token.user_id != user.pk or token.name != "Dashboard session":
            return None
        method = token.login_method
        return method if method in ControlToken.LoginMethod.values else None


class MeView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        memberships = (
            AccountMembership.objects.select_related("account")
            .filter(user=request.user, is_active=True, account__is_active=True)
            .order_by("account__name")
        )
        saml_account_id = getattr(request.auth, "saml_account_id", None)
        if saml_account_id is not None:
            memberships = memberships.filter(account_id=saml_account_id)
        cli_workspace_id = getattr(request.auth, "cli_workspace_id", None)
        if cli_workspace_id is not None:
            memberships = memberships.filter(account_id=cli_workspace_id)
        response = Response(
            {
                "user": AccountProfileSerializer(
                    request.user,
                    context={"token": request.auth},
                ).data,
                "support_staff": bool(
                    request.user.is_staff and saml_account_id is None and cli_workspace_id is None
                ),
                "memberships": AccountMembershipSerializer(memberships, many=True).data,
            }
        )

        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(request=ProfileNameInput, responses={200: AccountProfileSerializer})
    @transaction.atomic
    def patch(self, request):
        # Account identity is shared by environments. A project key or an
        # account-wide automation credential cannot change personal details.
        if request.auth.name != "Dashboard session":
            raise PermissionDenied("A signed-in dashboard session is required.")
        form = ProfileNameInput(data=request.data)
        form.is_valid(raise_exception=True)
        user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
        if user is None or not (
            ControlToken.objects.select_for_update().filter(
                pk=request.auth.pk, user=user, name="Dashboard session", is_active=True,
                revoked_at__isnull=True, expires_at__gt=timezone.now(),
            ).first()
        ):
            raise PermissionDenied("Sign in again before editing your profile.")
        user.first_name, user.last_name = form.validated_data["full_name"]
        user.save(update_fields=["first_name", "last_name"])
        response = Response(AccountProfileSerializer(user, context={"token": request.auth}).data)
        response["Cache-Control"] = "private, no-store"
        return response
