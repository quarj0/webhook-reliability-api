"""controlplane API controllers for the Hookstride Control API."""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import ControlToken
from apps.controlplane.serializers import UserSerializer
from apps.security.session_metadata import api_login_metadata

User = get_user_model()
REGULAR_LOGIN_METHODS = frozenset({
    ControlToken.LoginMethod.EMAIL_CODE,
    ControlToken.LoginMethod.GOOGLE,
    ControlToken.LoginMethod.PASSWORD,
})


def _issue_control_token(
    user, *, name: str = "Dashboard session", mfa_verified=False, dashboard_without_mfa=False,
    request=None, login_method=None,
) -> tuple[ControlToken, str]:
    # Dashboard login credentials are short-lived; explicitly named legacy
    # integration credentials retain their configured expiry. Dedicated
    # management tokens remain independently configurable.
    ttl_hours = settings.CONTROL_TOKEN_TTL_HOURS
    if name == "Dashboard session":
        ttl_hours = min(ttl_hours, 12)
    expires_at = timezone.now() + timedelta(hours=ttl_hours)
    return ControlToken.issue(
        user=user, name=name, expires_at=expires_at, mfa_verified=mfa_verified,
        dashboard_without_mfa=dashboard_without_mfa, login_method=login_method,
        **(api_login_metadata(request) if name == "Dashboard session" else {}),
    )


def _auth_payload(user, token: ControlToken, raw_token: str) -> dict:
    return {
        "token": raw_token,
        "expires_at": token.expires_at,
        "user": UserSerializer(user).data,
    }


class ControlPlaneAuthenticatedView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [IsAuthenticated]
