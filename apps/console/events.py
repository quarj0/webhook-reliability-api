"""Hookstride developer console: events features."""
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
    _console_action,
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
def send_test_event(request):
    def action(project, membership, projects):
        endpoint = get_object_or_404(
            Endpoint, id=request.POST.get("endpoint_id"), project=project, is_active=True
        )
        try:
            with transaction.atomic():
                consume_event_quota(project)
                event = Event.objects.create(
                    endpoint=endpoint,
                    event_type="webhook.test",
                    payload={"message": "Hello from Hookstride!"},
                )
                transaction.on_commit(
                    lambda: deliver_event.delay(str(event.id)), robust=True
                )
        except EventQuotaExceeded:
            return _render_console(
                request, project, membership, projects, error="Monthly event limit reached."
            )
        messages.success(request, "Test event queued. Check its delivery status below.")
        return redirect(f"/app/?project={project.id}#activity")

    return _console_action(
        request, action=action, minimum_role=AccountMembership.Role.CONTRIBUTOR
    )


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET"])
def event_details(request, event_id):
    project, membership, projects = _select_project(request)
    event = get_object_or_404(
        Event.objects.select_related("endpoint").prefetch_related("attempts"),
        id=event_id,
        endpoint__project=project,
    )
    return render(
        request,
        "dashboard/event.html",
        {
            "event": event,
            "project": project,
            "projects": projects,
            "payload_json": json.dumps(event.payload, indent=2),
        },
    )
