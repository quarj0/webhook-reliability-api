"""Secure MFA enrollment and second step of passwordless sign-in."""

import time

from django import forms
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from .mfa import check_code, has_mfa, start_enrollment
from .passwordless import require_secure_transport


class CodeForm(forms.Form):
    code = forms.CharField(max_length=32, strip=True)


def _page(request, *, heading, form=None, error="", secret="", uri="", recovery=None):
    return render(request, "dashboard/mfa.html", {
        "heading": heading, "form": form or CodeForm(), "error": error,
        "secret": secret, "uri": uri, "recovery": recovery or [],
    })


@never_cache
@require_http_methods(["GET", "POST"])
def mfa_challenge(request):
    user_id = request.session.get("auth_mfa_pending_id")
    created = request.session.get("auth_mfa_pending_at", 0)
    if not user_id or time.time() - created > 600:
        request.session.pop("auth_mfa_pending_id", None)
        return redirect("console-login")
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None or not has_mfa(user):
        return redirect("console-login")
    if request.method == "GET":
        return _page(request, heading="Complete two-step verification")
    form = CodeForm(request.POST)
    if not form.is_valid():
        return _page(request, heading="Complete two-step verification", form=form)
    try:
        require_secure_transport(request)
        attempt_key = f"mfa:attempts:{user.pk}"
        if not cache.add(attempt_key, 1, timeout=900):
            if cache.incr(attempt_key) > 5:
                raise ValidationError("Too many failed attempts. Try again later.")
        check_code(user, form.cleaned_data["code"])
        cache.delete(attempt_key)
        request.session.pop("auth_mfa_pending_id", None)
        request.session.pop("auth_mfa_pending_at", None)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        from .auth_views import _pending_invitation
        _pending_invitation(request, user)
        return redirect("console")
    except ValidationError as exc:
        return _page(
            request, heading="Complete two-step verification", form=form,
            error=str(exc.detail),
        )


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET", "POST"])
def mfa_setup(request):
    try:
        require_secure_transport(request)
    except ValidationError as exc:
        return _page(request, heading="Set up your authenticator", error=str(exc.detail))
    if has_mfa(request.user):
        return redirect("console")
    if request.method == "GET":
        uri, secret = start_enrollment(request.user)
        return _page(
            request, heading="Set up two-step verification", secret=secret, uri=uri
        )
    form = CodeForm(request.POST)
    if not form.is_valid():
        return _page(request, heading="Set up two-step verification", form=form)
    try:
        recovery_codes = check_code(request.user, form.cleaned_data["code"], enrolling=True)
    except ValidationError as exc:
        return _page(
            request, heading="Set up two-step verification", form=form,
            error=str(exc.detail),
        )
    return _page(
        request, heading="Save your recovery codes", recovery=recovery_codes
    )
