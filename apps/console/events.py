"""Hookstride developer console: events features."""

import json

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.console.common import _select_project
from apps.webhooks.models import Event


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
