"""MFA challenge, POST-only enrollment secrets and recovery code delivery."""

import time

from django import forms
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import AccountMembership
from apps.security.mfa import (
    check_code,
    has_mfa,
    mark_session_mfa_verified,
    sign_in_identity_stamp,
    start_enrollment,
)
from apps.security.passwordless import require_secure_transport


class CodeForm(forms.Form):
    code = forms.CharField(max_length=32, strip=True)


def _page(request, *, heading, form=None, error="", enrollment=False):
    return render(
        request,
        "dashboard/mfa.html",
        {
            "heading": heading,
            "form": form or CodeForm(),
            "error": error,
            "enrollment": enrollment,
        },
    )


@never_cache
@require_http_methods(["GET", "POST"])
def mfa_challenge(request):
    user_id = request.session.get("auth_mfa_pending_id")
    created = request.session.get("auth_mfa_pending_at", 0)
    if not user_id or time.time() - created > 600:
        request.session.pop("auth_mfa_pending_id", None)
        return redirect("console-login")
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if (user is None or not has_mfa(user)
            or request.session.get("auth_mfa_pending_identity") != sign_in_identity_stamp(user)):
        return redirect("console-login")
    if request.method == "GET":
        return _page(request, heading="Complete two-step verification")
    form = CodeForm(request.POST)
    if not form.is_valid():
        return _page(request, heading="Complete two-step verification", form=form)
    try:
        require_secure_transport(request)
        with transaction.atomic():
            user = get_user_model().objects.select_for_update().filter(
                pk=user.pk, is_active=True,
            ).first()
            if (
                user is None
                or request.session.get("auth_mfa_pending_identity") != sign_in_identity_stamp(user)
            ):
                return redirect("console-login")
            attempt_key = f"mfa:attempts:{user.pk}"
            if not cache.add(attempt_key, 1, timeout=900) and cache.incr(attempt_key) > 5:
                raise ValidationError("Too many failed attempts. Try again later.")
            check_code(user, form.cleaned_data["code"])
            cache.delete(attempt_key)
            request.session.pop("auth_mfa_pending_id", None)
            request.session.pop("auth_mfa_pending_at", None)
            request.session.pop("auth_mfa_pending_identity", None)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            mark_session_mfa_verified(request, user)
            from apps.security.auth_views import _pending_invitation

            _pending_invitation(request, user)
            return redirect("console")
    except ValidationError as exc:
        return _page(
            request,
            heading="Complete two-step verification",
            form=form,
            error=str(exc.detail),
        )


@never_cache
@login_required(login_url="console-login")
@require_GET
def mfa_setup(request):
    try:
        require_secure_transport(request)
    except ValidationError as exc:
        return _page(
            request, heading="Set up your authenticator", error=str(exc.detail)
        )
    if has_mfa(request.user):
        from apps.console.views import _select_project

        project, membership, _ = _select_project(request, allow_empty=True)
        return render(
            request,
            "dashboard/mfa_status.html",
            {"project": project, "membership": membership, "active_page": "mfa"},
        )
    # No credentials are generated or placed in the GET/template response.
    return _page(request, heading="Set up two-step verification", enrollment=True)


@never_cache
@login_required(login_url="console-login")
@require_POST
def mfa_enrollment_start(request):
    try:
        require_secure_transport(request)
        if has_mfa(request.user):
            raise ValidationError("MFA is already enabled.")
        uri, secret = start_enrollment(request.user)
        return JsonResponse({"uri": uri, "secret": secret})
    except ValidationError as exc:
        return JsonResponse({"error": str(exc.detail)}, status=400)


@never_cache
@login_required(login_url="console-login")
@require_POST
def mfa_enrollment_confirm(request):
    try:
        require_secure_transport(request)
        form = CodeForm(request.POST)
        if not form.is_valid():
            raise ValidationError("Enter an authenticator code.")
        attempt_key = f"mfa:enroll:attempts:{request.user.pk}"
        if not cache.add(attempt_key, 1, timeout=900) and cache.incr(attempt_key) > 5:
            raise ValidationError("Too many attempts. Try again later.")
        recovery = check_code(request.user, form.cleaned_data["code"], enrolling=True)
        mark_session_mfa_verified(request, request.user)
        cache.delete(attempt_key)
        return JsonResponse({"recovery_codes": recovery})
    except ValidationError as exc:
        return JsonResponse({"error": str(exc.detail)}, status=400)


@never_cache
@login_required(login_url="console-login")
@require_GET
def mfa_deferred(request):
    """Restricted onboarding page, never an MFA bypass for privileged actions."""
    try:
        require_secure_transport(request)
    except ValidationError:
        return redirect("console-mfa-setup")
    if has_mfa(request.user):
        return redirect("console")
    is_privileged = AccountMembership.objects.filter(
        user=request.user,
        is_active=True,
        role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN],
    ).exists()
    if not is_privileged:
        return redirect("console")
    # Never load workspace data or any credentials on this page.
    return render(request, "dashboard/mfa_deferred.html")
