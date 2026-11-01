"""Hookstride developer console: auth features."""
# ruff: noqa: F401

import hashlib
import json
import uuid
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST
from rest_framework.exceptions import ValidationError

from apps.controlplane.access import ROLE_LEVEL
from apps.controlplane.models import AccountMembership, ProjectSubscription, WorkspaceAuditEvent
from apps.controlplane.serializers import ProjectCreateSerializer, RegistrationSerializer
from apps.controlplane.services import register_account
from apps.ingress.models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
    new_source_secret,
)
from apps.ingress.serializers import EndpointDeliveryContractSerializer
from apps.ingress.verification import valid_event_pattern, valid_match_path
from apps.webhooks.models import APIKey, Endpoint, Event, Project
from apps.webhooks.serializers import EndpointCreateSerializer, EndpointSerializer
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota, get_current_usage


class SignUpForm(forms.Form):
    email = forms.EmailField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, strip=False)
    account_name = forms.CharField(max_length=120, label="Workspace name")
    project_name = forms.CharField(
        max_length=120, initial="Production", widget=forms.HiddenInput
    )

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        serializer = RegistrationSerializer(data=cleaned)
        if not serializer.is_valid():
            for field, errors in serializer.errors.items():
                for error in errors if isinstance(errors, list) else [errors]:
                    self.add_error(field if field in self.fields else None, str(error))
            return cleaned
        return serializer.validated_data


class SignInForm(forms.Form):
    email = forms.EmailField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, strip=False)


def _auth_limited(request, category: str, email: str, limit: int) -> bool:
    # Use REMOTE_ADDR rather than trusting user-controlled forwarded headers.
    identity = f"{request.META.get('REMOTE_ADDR', '')}:{email.lower()}"
    digest = hashlib.sha256(identity.encode()).hexdigest()
    key = f"console-auth:{category}:{digest}"
    if cache.get(key, 0) >= limit:
        return True
    if not cache.add(key, 1, timeout=900):
        try:
            cache.incr(key)
        except (ValueError, NotImplementedError):
            cache.set(key, cache.get(key, 0) + 1, timeout=900)
    return False


def _login_page(request, *, signup: bool, form=None, error=""):
    template = "dashboard/auth.html"
    form = form or (SignUpForm() if signup else SignInForm())
    return render(request, template, {"signup": signup, "form": form, "error": error})


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def sign_up(request):
    if request.user.is_authenticated:
        return redirect("console")
    if request.method == "GET":
        return _login_page(request, signup=True)
    form = SignUpForm(request.POST)
    if _auth_limited(request, "register", request.POST.get("email", ""), 5):
        return _login_page(request, signup=True, form=form, error="Please try again later.")
    if not form.is_valid():
        return _login_page(request, signup=True, form=form)
    try:
        user = register_account(form.cleaned_data)
    except ValidationError as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            for field, errors in detail.items():
                for err in errors if isinstance(errors, list) else [errors]:
                    form.add_error(field if field in form.fields else None, str(err))
            return _login_page(request, signup=True, form=form)
        return _login_page(request, signup=True, form=form, error="Could not create account.")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("console")


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if request.user.is_authenticated:
        return redirect("console")
    if request.method == "GET":
        return _login_page(request, signup=False)
    form = SignInForm(request.POST)
    if _auth_limited(request, "login", request.POST.get("email", ""), 12):
        return _login_page(request, signup=False, form=form, error="Please try again later.")
    if not form.is_valid():
        return _login_page(request, signup=False, form=form)
    user = authenticate(
        request,
        username=form.cleaned_data["email"].lower(),
        password=form.cleaned_data["password"],
    )
    if user is None or not user.is_active:
        return _login_page(
            request, signup=False, form=form, error="Incorrect email or password."
        )
    login(request, user)
    return redirect("console")


@require_POST
def sign_out(request):
    logout(request)
    return redirect("docs")
