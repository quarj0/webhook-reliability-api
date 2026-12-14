"""Hookstride developer console: events features."""

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from apps.console.common import _console_action, _render_console, _select_project
from apps.controlplane.models import AccountMembership
from apps.events.delivery_plane import DjangoDeliveryDisabled
from apps.webhooks.models import Endpoint, Event
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota


@never_cache
@login_required(login_url="console-login")
@require_POST
def send_test_event(request):
    def action(project, membership, projects):
        endpoint = get_object_or_404(
            Endpoint,
            id=request.POST.get("endpoint_id"),
            project=project,
            is_active=True,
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
        except (EventQuotaExceeded, DjangoDeliveryDisabled) as exc:
            error = (
                "Monthly event limit reached."
                if isinstance(exc, EventQuotaExceeded)
                else str(exc.detail["detail"])
            )
            return _render_console(
                request,
                project,
                membership,
                projects,
                error=error,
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
