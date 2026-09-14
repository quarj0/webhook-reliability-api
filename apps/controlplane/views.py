import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.webhooks.models import Account, APIKey, Project, UsageMonthly
from apps.webhooks.serializers import UsageMonthlySerializer
from apps.webhooks.usage import get_current_usage

from .access import get_project_membership, require_role
from .authentication import ControlPlaneTokenAuthentication
from .models import AccountMembership, ControlToken, ProjectSubscription
from .serializers import (
    AccountMembershipSerializer,
    APIKeyIssuedResponseSerializer,
    APIKeyIssueSerializer,
    AuthTokenResponseSerializer,
    ControlAPIKeySerializer,
    ControlProjectSerializer,
    LoginSerializer,
    ProjectCreateSerializer,
    ProjectSubscriptionSerializer,
    ProjectUsageResponseSerializer,
    RegistrationSerializer,
    UserSerializer,
)
from .throttling import ControlAuthRateThrottle

User = get_user_model()


def _issue_control_token(user, *, name: str = "Dashboard session") -> tuple[ControlToken, str]:
    expires_at = timezone.now() + timedelta(hours=settings.CONTROL_TOKEN_TTL_HOURS)
    return ControlToken.issue(user=user, name=name, expires_at=expires_at)


def _account_slug(name: str) -> str:
    base = slugify(name)[:60] or "account"
    return f"{base}-{uuid.uuid4().hex[:8]}"


def _auth_payload(user, token: ControlToken, raw_token: str) -> dict:
    return {
        "token": raw_token,
        "expires_at": token.expires_at,
        "user": UserSerializer(user).data,
    }


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ControlAuthRateThrottle]

    @extend_schema(request=RegistrationSerializer, responses={201: AuthTokenResponseSerializer})
    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            try:
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=data["email"],
                        email=data["email"],
                        password=data["password"],
                    )
            except IntegrityError as exc:
                raise ValidationError(
                    {"email": "An account with this email already exists."}
                ) from exc

            account = Account.objects.create(
                name=data["account_name"],
                slug=_account_slug(data["account_name"]),
            )
            AccountMembership.objects.create(
                account=account,
                user=user,
                role=AccountMembership.Role.OWNER,
            )
            project_slug = slugify(data["project_name"])[:80] or "production"
            project = Project.objects.create(
                account=account,
                name=data["project_name"],
                slug=project_slug,
                monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
            )
            ProjectSubscription.objects.create(
                project=project,
                provider=ProjectSubscription.Provider.DIRECT,
                plan_code="free",
                status=ProjectSubscription.Status.ACTIVE,
            )
            token, raw_token = _issue_control_token(user)

        return Response(
            _auth_payload(user, token, raw_token),
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ControlAuthRateThrottle]

    @extend_schema(request=LoginSerializer, responses={200: AuthTokenResponseSerializer})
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

        token, raw_token = _issue_control_token(user)
        return Response(_auth_payload(user, token, raw_token))


class ControlPlaneAuthenticatedView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [IsAuthenticated]


class LogoutView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        request.auth.revoke()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        memberships = (
            AccountMembership.objects.select_related("account")
            .filter(user=request.user, is_active=True, account__is_active=True)
            .order_by("account__name")
        )
        return Response(
            {
                "user": UserSerializer(request.user).data,
                "memberships": AccountMembershipSerializer(memberships, many=True).data,
            }
        )


class ProjectListCreateView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ControlProjectSerializer(many=True))
    def get(self, request):
        memberships = AccountMembership.objects.filter(
            user=request.user,
            is_active=True,
            account__is_active=True,
        )
        role_map = {str(item.account_id): item.role for item in memberships}
        projects = (
            Project.objects.select_related("account", "subscription")
            .filter(account_id__in=role_map, is_active=True)
            .order_by("account__name", "name")
        )
        return Response(
            ControlProjectSerializer(
                projects,
                many=True,
                context={"role_map": role_map},
            ).data
        )

    @extend_schema(request=ProjectCreateSerializer, responses={201: ControlProjectSerializer})
    def post(self, request):
        serializer = ProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        membership = get_object_or_404(
            AccountMembership.objects.select_related("account"),
            account_id=data["account_id"],
            user=request.user,
            is_active=True,
            account__is_active=True,
        )
        require_role(membership, AccountMembership.Role.ADMIN)

        if Project.objects.filter(account=membership.account, slug=data["slug"]).exists():
            raise ValidationError({"slug": "A project with this slug already exists."})

        with transaction.atomic():
            try:
                with transaction.atomic():
                    project = Project.objects.create(
                        account=membership.account,
                        name=data["name"],
                        slug=data["slug"],
                        monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
                    )
            except IntegrityError as exc:
                raise ValidationError(
                    {"slug": "A project with this slug already exists."}
                ) from exc

            ProjectSubscription.objects.create(
                project=project,
                provider=ProjectSubscription.Provider.DIRECT,
                plan_code="free",
                status=ProjectSubscription.Status.ACTIVE,
            )

        return Response(
            ControlProjectSerializer(
                project,
                context={"role_map": {str(project.account_id): membership.role}},
            ).data,
            status=status.HTTP_201_CREATED,
        )


class ProjectDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ControlProjectSerializer)
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        return Response(
            ControlProjectSerializer(
                project,
                context={"role_map": {str(project.account_id): membership.role}},
            ).data
        )


class ProjectUsageView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ProjectUsageResponseSerializer)
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        current = get_current_usage(project)
        history = UsageMonthly.objects.filter(project=project).order_by("-period_start")[:12]
        subscription = getattr(project, "subscription", None)
        return Response(
            {
                "current": UsageMonthlySerializer(current).data,
                "history": UsageMonthlySerializer(history, many=True).data,
                "subscription": (
                    ProjectSubscriptionSerializer(subscription).data if subscription else None
                ),
            }
        )


class ProjectSubscriptionView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ProjectSubscriptionSerializer)
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        subscription = get_object_or_404(ProjectSubscription, project=project)
        return Response(ProjectSubscriptionSerializer(subscription).data)


class ProjectAPIKeyListCreateView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=ControlAPIKeySerializer(many=True))
    def get(self, request, project_id):
        project, _ = get_project_membership(request.user, project_id)
        api_keys = APIKey.objects.filter(project=project).order_by("-created_at")
        return Response(ControlAPIKeySerializer(api_keys, many=True).data)

    @extend_schema(request=APIKeyIssueSerializer, responses={201: APIKeyIssuedResponseSerializer})
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        serializer = APIKeyIssueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        api_key, raw_key = APIKey.issue(
            project=project,
            name=serializer.validated_data["name"],
        )
        expires_days = serializer.validated_data.get(
            "expires_days",
            settings.CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS,
        )
        if expires_days > 0:
            api_key.expires_at = timezone.now() + timedelta(days=expires_days)
            api_key.save(update_fields=["expires_at"])

        return Response(
            {
                "api_key": ControlAPIKeySerializer(api_key).data,
                "key": raw_key,
            },
            status=status.HTTP_201_CREATED,
        )


class ProjectAPIKeyRevokeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={204: None})
    def delete(self, request, project_id, key_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        api_key = get_object_or_404(APIKey, id=key_id, project=project)
        api_key.revoke()
        return Response(status=status.HTTP_204_NO_CONTENT)
