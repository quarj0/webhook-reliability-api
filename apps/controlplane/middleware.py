"""Enforce stronger authentication for privileged workspace access."""

from django.shortcuts import redirect

from apps.security.recovery_generation import invalidate_stale_browser_session

from .mfa import has_mfa, session_mfa_verified, start_session_mfa_challenge
from .models import AccountMembership


class PrivilegedMFAMiddleware:
    """Owners/admins enroll MFA before they can use the workspace dashboard."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith("/app/"):
            invalidate_stale_browser_session(request)
        exempt = (
            "/app/login/",
            "/app/register/",
            "/app/verify/",
            "/app/google/",
            "/app/mfa/",
            "/app/security/pending/",
            "/app/invitations/accept/",
            "/app/logout/",
        )
        if (
            path.startswith("/app/")
            and not any(path.startswith(prefix) for prefix in exempt)
            and request.user.is_authenticated
            and AccountMembership.objects.filter(
                user=request.user,
                is_active=True,
                role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
            ).exists()
        ):
            if not has_mfa(request.user):
                return redirect("console-mfa-setup")
            if not session_mfa_verified(request):
                start_session_mfa_challenge(request, request.user)
                return redirect("console-mfa-challenge")
        return self.get_response(request)
