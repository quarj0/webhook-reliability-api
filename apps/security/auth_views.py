"""Passwordless dashboard login and Google OIDC callback views."""

import logging
import uuid

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import AccountMembership, OAuthIdentity
from apps.security.google_oidc import finish_google, start_google
from apps.security.mfa import has_mfa, session_mfa_verified, start_session_mfa_challenge
from apps.security.passwordless import (
    accept_invitation,
    active_invitation_for_email,
    consume_code,
    email_address,
    issue_code,
    issue_login_code,
    registered_user,
    require_secure_transport,
    verified_user,
)
from apps.workspaces.invite_handoff import mark_invite_accepted

logger = logging.getLogger(__name__)


class EmailForm(forms.Form):
    email = forms.EmailField(max_length=150)


class WorkspaceForm(EmailForm):
    workspace_name = forms.CharField(max_length=120, label="Workspace name")


class CodeForm(forms.Form):
    challenge = forms.UUIDField(widget=forms.HiddenInput)
    code = forms.CharField(min_length=8, max_length=8)


def _message(exc):
    detail = getattr(exc, "detail", None)
    if isinstance(detail, list):
        return " ".join(str(item) for item in detail)
    return str(detail or exc)


def _auth_page(request, *, signup, form=None, error=""):
    return render(
        request,
        "dashboard/passwordless.html",
        {
            "signup": signup,
            "form": form or (WorkspaceForm() if signup else EmailForm()),
            "error": error,
            "google_enabled": bool(
                getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
                and getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "")
            ),
        },
    )


@never_cache
@require_http_methods(["GET", "POST"])
def sign_up(request):
    if request.user.is_authenticated:
        return redirect("console")
    if request.method == "GET":
        return _auth_page(request, signup=True)
    form = WorkspaceForm(request.POST)
    if not form.is_valid():
        return _auth_page(request, signup=True, form=form)
    try:
        challenge = issue_code(
            email=form.cleaned_data["email"],
            workspace_name=form.cleaned_data["workspace_name"],
            request=request,
        )
    except (ValidationError, ImproperlyConfigured) as exc:
        return _auth_page(request, signup=True, form=form, error=_message(exc))
    return redirect(f"/app/verify/?challenge={challenge.pk}")


@never_cache
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if request.user.is_authenticated:
        return redirect("console")
    if request.method == "GET":
        return _auth_page(request, signup=False)
    form = EmailForm(request.POST)
    if not form.is_valid():
        return _auth_page(request, signup=False, form=form)
    try:
        challenge_id = issue_login_code(
            email=form.cleaned_data["email"],
            request=request,
            invitation_token=request.session.get("workspace_invite_token"),
        )
    except (ValidationError, ImproperlyConfigured) as exc:
        return _auth_page(request, signup=False, form=form, error=_message(exc))
    return redirect(f"/app/verify/?challenge={challenge_id}")


def _pending_invitation(request, user):
    token = request.session.pop("workspace_invite_token", None)
    if token:
        try:
            accept_invitation(token=token, user=user)
            mark_invite_accepted(request)
        except ValidationError:
            # Invitation remains unaccepted. The user can request a new link.
            logger.info("An invitation could not be accepted after verified login.")
    if not AccountMembership.objects.filter(user=user, is_active=True).exists():
        from apps.security.passwordless import _provision_workspace

        _provision_workspace(user, user.email.split("@")[0].replace(".", " ").title())


def _finalize_login(request, user):
    if not user.is_active:
        return redirect("console-login")
    if has_mfa(user):
        request.session.cycle_key()
        start_session_mfa_challenge(request, user)
        return redirect("console-mfa-challenge")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    _pending_invitation(request, user)
    return redirect("console")


@never_cache
@require_http_methods(["GET", "POST"])
def verify_email(request):
    if request.user.is_authenticated:
        return redirect("console")
    try:
        challenge_id = uuid.UUID(
            str(request.POST.get("challenge") or request.GET.get("challenge"))
        )
    except (TypeError, ValueError):
        return redirect("console-login")
    if request.method == "GET":
        return render(
            request, "dashboard/verify.html", {"challenge": challenge_id, "error": ""}
        )
    form = CodeForm(request.POST)
    if not form.is_valid() or form.cleaned_data.get("challenge") != challenge_id:
        return render(
            request,
            "dashboard/verify.html",
            {"challenge": challenge_id, "error": "Enter the eight-character code."},
        )
    try:
        require_secure_transport(request)
        challenge = consume_code(
            challenge_id=challenge_id, code=form.cleaned_data["code"].strip().upper()
        )
        with transaction.atomic():
            if challenge.workspace_name:
                user = verified_user(
                    email=challenge.email,
                    workspace_name=challenge.workspace_name,
                    create_workspace=not bool(
                        request.session.get("workspace_invite_token")
                    ),
                )
            else:
                user = registered_user(challenge.email)
                if user is None:
                    invite_token = request.session.get("workspace_invite_token")
                    if (
                        active_invitation_for_email(
                            token=invite_token, email=challenge.email
                        )
                        is None
                    ):
                        raise ValidationError("Invalid or expired code.")
                    # The invitation is checked again at verification, then
                    # membership creation is atomic with account provisioning.
                    with transaction.atomic():
                        user = verified_user(email=challenge.email, create_workspace=False)
                        accept_invitation(token=invite_token, user=user)
                    mark_invite_accepted(request)
                    request.session.pop("workspace_invite_token", None)
            user = get_user_model().objects.select_for_update().filter(
                pk=user.pk, is_active=True, username__iexact=challenge.email,
                email__iexact=challenge.email,
            ).first()
            if user is None:
                raise ValidationError("Invalid or expired code.")
            pending_google = request.session.pop("pending_google_link", None)
            if (
                isinstance(pending_google, dict)
                and email_address(pending_google.get("email", "")) == challenge.email
            ):
                with transaction.atomic():
                    identity, created = OAuthIdentity.objects.get_or_create(
                        provider="google",
                        subject=pending_google["sub"],
                        defaults={"user": user},
                    )
                    if not created and identity.user_id != user.pk:
                        raise ValidationError("Google identity already linked.")
            return _finalize_login(request, user)
    except (ValidationError, ImproperlyConfigured, IntegrityError) as exc:
        return render(
            request,
            "dashboard/verify.html",
            {
                "challenge": challenge_id,
                "error": _message(exc),
            },
        )


@never_cache
@require_http_methods(["GET"])
def google_begin(request):
    if request.user.is_authenticated:
        return redirect("console")
    try:
        request.session["google_signup_intent"] = request.GET.get("intent") == "signup"
        return start_google(request)
    except (ValidationError, ImproperlyConfigured) as exc:
        return _auth_page(request, signup=False, error=_message(exc))


@never_cache
@require_http_methods(["GET"])
def google_callback(request):
    if request.user.is_authenticated:
        return redirect("console")
    try:
        claims = finish_google(request)
        is_signup = request.session.pop("google_signup_intent", False)
        invite_token = request.session.get("workspace_invite_token")
        invitation = active_invitation_for_email(
            token=invite_token, email=claims["email"]
        )
        if (
            not is_signup
            and registered_user(claims["email"]) is None
            and invitation is None
        ):
            return _auth_page(
                request,
                signup=False,
                error=(
                    "This email isn't associated with a Hookstride account. "
                    "Create an account first."
                ),
            )
        invitation_accepted = False
        with transaction.atomic():
            try:
                user = verified_user(
                    email=claims["email"],
                    google_subject=claims["sub"],
                    google_name=claims.get("name", ""),
                    create_workspace=is_signup and invitation is None,
                )
            except ValidationError:
                # An existing email-only account must verify its email before
                # linking to a new Google subject; never silently take it over.
                request.session["pending_google_link"] = {
                    "email": email_address(claims["email"]),
                    "sub": claims["sub"],
                }
                return _auth_page(
                    request,
                    signup=False,
                    form=EmailForm(initial={"email": claims["email"]}),
                    error="Verify your email once to link Google sign-in.",
                )
            if invitation is not None and not has_mfa(user):
                # New invitees have no existing MFA to challenge. Accept the
                # exact verified-email invitation atomically with creation.
                # Owners/admins still must enroll MFA before dashboard access.
                accept_invitation(token=invite_token, user=user)
                invitation_accepted = True
                request.session.pop("workspace_invite_token", None)
            # For an existing MFA user, keep the token in the session until
            # _pending_invitation runs *after* successful MFA verification.
        if invitation_accepted:
            mark_invite_accepted(request)
        return _finalize_login(request, user)
    except (ValidationError, ImproperlyConfigured) as exc:
        return _auth_page(request, signup=False, error=_message(exc))


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["POST"])
def sign_out(request):
    logout(request)
    return redirect("docs")


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET", "POST"])
def control_token(request):
    """Issue a Control API token only from an HTTPS, MFA-verified dashboard session."""
    try:
        require_secure_transport(request)
    except ValidationError as exc:
        return render(
            request,
            "dashboard/control_token.html",
            {
                "token": "",
                "error": _message(exc),
            },
            status=403,
        )
    if not has_mfa(request.user):
        return redirect("console-mfa-setup")
    if not session_mfa_verified(request):
        start_session_mfa_challenge(request, request.user)
        return redirect("console-mfa-challenge")
    if request.method == "GET":
        from apps.console.views import _select_project

        project, membership, _ = _select_project(request)
        return render(
            request,
            "dashboard/control_token.html",
            {
                "token": "",
                "error": "",
                "project": project,
                "membership": membership,
                "active_page": "token",
            },
        )
    from apps.controlplane.views import _issue_control_token

    _, secret = _issue_control_token(
        request.user, name="Dashboard generated token", mfa_verified=True
    )
    from django.http import JsonResponse

    return JsonResponse({"token": secret})
