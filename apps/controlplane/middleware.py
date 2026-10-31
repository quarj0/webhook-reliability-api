"""Enforce stronger authentication for privileged workspace access."""

from django.shortcuts import redirect
from django.urls import reverse

from .models import AccountMembership
from .mfa import has_mfa


class PrivilegedMFAMiddleware:
    """Owners/admins enroll MFA before they can use the workspace dashboard."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        exempt = (
            "/app/login/", "/app/register/", "/app/verify/",
            "/app/google/", "/app/mfa/", "/app/invitations/accept/",
            "/app/logout/",
        )
        if (
            path.startswith("/app/")
            and not any(path.startswith(prefix) for prefix in exempt)
            and request.user.is_authenticated
            and AccountMembership.objects.filter(
                user=request.user, is_active=True,
                role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
            ).exists()
            and not has_mfa(request.user)
        ):
            return redirect("console-mfa-setup")
        return self.get_response(request)
