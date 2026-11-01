"""Hookstride developer console: projects features."""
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

from apps.console.common import (
    _render_console,
    _select_project,
)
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


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_project(request):
    project, membership, projects = _select_project(request)
    if ROLE_LEVEL[membership.role] < ROLE_LEVEL[AccountMembership.Role.ADMIN]:
        return HttpResponseForbidden("Insufficient permissions.")
    serializer = ProjectCreateSerializer(
        data={
            "account_id": str(project.account_id),
            "name": request.POST.get("name", "").strip(),
        }
    )
    if not serializer.is_valid():
        return _render_console(
            request, project, membership, projects, error="Enter a valid project name."
        )
    data = serializer.validated_data
    if Project.objects.filter(account=project.account, slug=data["slug"]).exists():
        return _render_console(
            request, project, membership, projects, error="This project already exists."
        )
    try:
        with transaction.atomic():
            created = Project.objects.create(
                account=project.account,
                name=data["name"],
                slug=data["slug"],
                monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
            )
            ProjectSubscription.objects.create(
                project=created,
                provider=ProjectSubscription.Provider.DIRECT,
                plan_code="free",
                status=ProjectSubscription.Status.ACTIVE,
            )
    except IntegrityError:
        return _render_console(
            request, project, membership, projects, error="This project already exists."
        )
    messages.success(request, "Project created.")
    return redirect(f"/app/?project={created.id}")



# An explicit duration allows the operator to choose without exposing an
# unbounded server-configurable lifetime. Zero means no expiration and is an
# intentional user selection, never the default.
