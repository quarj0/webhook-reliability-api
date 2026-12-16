import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from apps.security.mfa_policy import deferred_enrollment

from .models import AccountMembership, ControlToken, UserMFA
from .rapidapi import provision_rapidapi_identity


class ControlPlaneTokenAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = get_authorization_header(request).decode("utf-8").strip()
        if not header:
            return None

        scheme, separator, raw_token = header.partition(" ")
        if (
            not separator
            or scheme.lower() != self.keyword.lower()
            or not raw_token.strip()
        ):
            raise AuthenticationFailed("Invalid Authorization header.")

        raw_token = raw_token.strip()
        parts = raw_token.split("_", 2)
        if len(parts) != 3 or parts[0] != "whrctl" or not parts[1]:
            raise AuthenticationFailed("Invalid control-plane token.")

        try:
            token = ControlToken.objects.select_related("user").get(prefix=parts[1])
        except ControlToken.DoesNotExist as exc:
            raise AuthenticationFailed("Invalid control-plane token.") from exc

        if not token.is_usable() or not token.matches(raw_token):
            raise AuthenticationFailed("Invalid or expired control-plane token.")
        if token.dashboard_without_mfa and not deferred_enrollment(token.user):
            raise AuthenticationFailed("Sign in again to verify your authenticator.")
        if not token.dashboard_without_mfa and AccountMembership.objects.filter(
            user=token.user,
            is_active=True,
            role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
        ).exists() and (
            token.mfa_verified_at is None
            or not UserMFA.objects.filter(
                user=token.user, confirmed_at__isnull=False
            ).exists()
        ):
            raise AuthenticationFailed(
                "Privileged API access requires an MFA-verified token."
            )

        now = timezone.now()
        if token.last_used_at is None or token.last_used_at < now - timedelta(
            minutes=5
        ):
            ControlToken.objects.filter(pk=token.pk).update(last_used_at=now)
            token.last_used_at = now

        return token.user, token

    def authenticate_header(self, request) -> str:
        return self.keyword


class RapidAPIPrincipal:
    def __init__(self, identity):
        self.identity = identity

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    @property
    def pk(self):
        return self.identity.pk

    def __str__(self) -> str:
        return f"rapidapi:{self.identity.external_id}"


class RapidAPIAuthentication(BaseAuthentication):
    def authenticate(self, request):
        if not settings.RAPIDAPI_ENABLED:
            raise AuthenticationFailed("RapidAPI ingress is disabled.")

        received_secret = request.headers.get("X-RapidAPI-Proxy-Secret", "")
        expected_secret = settings.RAPIDAPI_PROXY_SECRET
        if not received_secret or not secrets.compare_digest(
            received_secret, expected_secret
        ):
            raise AuthenticationFailed("Invalid RapidAPI proxy secret.")

        external_user = request.headers.get("X-RapidAPI-User", "").strip()
        subscription = request.headers.get("X-RapidAPI-Subscription", "").strip()
        identity = provision_rapidapi_identity(
            external_user=external_user,
            subscription_name=subscription,
            metadata={
                "rapidapi_version": request.headers.get("X-RapidAPI-Version", ""),
                "rapidapi_host": request.headers.get("X-RapidAPI-Host", ""),
            },
        )

        if not identity.project.is_active or not identity.project.account.is_active:
            raise AuthenticationFailed("RapidAPI consumer project is inactive.")

        return RapidAPIPrincipal(identity), identity

    def authenticate_header(self, request) -> str:
        return "RapidAPI"
