from datetime import timedelta

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from apps.security.mfa_policy import deferred_enrollment

from .models import CLI_DEVICE_TOKEN_PURPOSE, AccountMembership, ControlToken, UserMFA


class ControlPlaneTokenAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        try:
            header = get_authorization_header(request).decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("Invalid Authorization header.") from exc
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

        # Only explicitly scoped browser-authorized CLI tokens are activated.
        # Dormant SAML and all unknown credential families remain denied.
        if (token.login_method == ControlToken.LoginMethod.SAML
                or token.purpose not in ("", CLI_DEVICE_TOKEN_PURPOSE)):
            raise AuthenticationFailed("Invalid control-plane token.")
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

        if token.purpose == CLI_DEVICE_TOKEN_PURPOSE:
            from apps.security.cli_device_scope import enforce_cli_device_scope

            enforce_cli_device_scope(request, token)

        now = timezone.now()
        if token.last_used_at is None or token.last_used_at < now - timedelta(
            minutes=5
        ):
            ControlToken.objects.filter(pk=token.pk).update(last_used_at=now)
            token.last_used_at = now

        return token.user, token

    def authenticate_header(self, request) -> str:
        return self.keyword
