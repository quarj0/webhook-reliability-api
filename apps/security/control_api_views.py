"""security API controllers for the Hookstride Control API."""

from django.contrib.auth import authenticate
from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.base import (
    ControlPlaneAuthenticatedView,
    User,
    _auth_payload,
    _issue_control_token,
)
from apps.controlplane.models import AccountMembership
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
            token, raw_token = _issue_control_token(user, request=request)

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

        token, raw_token = _issue_control_token(user, request=request)
        return Response(_auth_payload(user, token, raw_token))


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
                "support_staff": bool(request.user.is_staff),
                "memberships": AccountMembershipSerializer(memberships, many=True).data,
            }
        )
