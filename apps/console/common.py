"""Hookstride developer console: common features."""

import json
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.controlplane.access import ROLE_LEVEL
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.ingress.control_api import shopify_ingest_origin
from apps.ingress.models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
)
from apps.webhooks.models import APIKey, Endpoint, Event, Project
from apps.webhooks.usage import get_current_usage
from apps.workspaces.invite_handoff import take_invite_handoff

SELECTED_PROJECT_SESSION_KEY = "console_selected_project_id"
KEY_EXPIRY_DAYS = {0, 7, 30, 90, 180, 365, 730, 1095}


def _projects(user):
    return (
        Project.objects.select_related("account")
        .filter(
            is_active=True,
            account__is_active=True,
            account__memberships__user=user,
            account__memberships__is_active=True,
        )
        .distinct()
        .order_by("account__name", "name")
    )


# The active workspace project belongs to this browser session, not to a global
# account preference. Always revalidate membership before using a remembered ID.


def _select_project(request, *, allow_empty=False):
    projects = _projects(request.user)
    explicit_id = request.POST.get("project_id") or request.GET.get("project")
    selected_id = explicit_id or request.session.get(SELECTED_PROJECT_SESSION_KEY)
    project = None
    if selected_id:
        try:
            project_uuid = uuid.UUID(str(selected_id))
        except (ValueError, AttributeError, TypeError) as exc:
            if explicit_id:
                raise Http404("Project not found.") from exc
        else:
            project = projects.filter(pk=project_uuid).first()
            if project is None and explicit_id:
                # Explicit cross-workspace requests must never silently switch
                # to a different project or expose its data.
                raise Http404("Project not found.")

    # A remembered project may have been removed, deactivated or revoked.
    # Fall back only for stale session state, never an explicit project ID.
    if project is None:
        project = projects.first()
    if project is None:
        request.session.pop(SELECTED_PROJECT_SESSION_KEY, None)
        if allow_empty:
            return None, None, projects
        raise Http404("Project not found.")

    membership = get_object_or_404(
        AccountMembership, account=project.account, user=request.user, is_active=True
    )
    current_id = str(project.pk)
    if request.session.get(SELECTED_PROJECT_SESSION_KEY) != current_id:
        request.session[SELECTED_PROJECT_SESSION_KEY] = current_id
    return project, membership, projects


def _may_write(membership):
    return ROLE_LEVEL[membership.role] >= ROLE_LEVEL[AccountMembership.Role.DEVELOPER]


def _render_console(request, project, membership, projects, *, secret=None, error=""):
    endpoints = list(
        Endpoint.objects.filter(project=project).order_by("-created_at")[:40]
    )
    if settings.WEBHOOK_INGRESS_ENABLED:
        contracts = {
            item.endpoint_id: item
            for item in EndpointDeliveryContract.objects.filter(
                endpoint__project=project
            )
        }
        for endpoint in endpoints:
            endpoint.ui_delivery_contract = contracts.get(endpoint.id)
            endpoint.ui_mapping_json = (
                json.dumps(contracts[endpoint.id].field_map, indent=2)
                if endpoint.id in contracts
                else "{}"
            )
    keys = list(APIKey.objects.filter(project=project).order_by("-created_at")[:20])
    events = list(
        Event.objects.select_related("endpoint")
        .filter(endpoint__project=project)
        .order_by("-created_at")[:15]
    )
    active_keys = (
        APIKey.objects.filter(project=project, is_active=True, revoked_at__isnull=True)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
        .count()
    )
    ready_endpoints = [endpoint for endpoint in endpoints if endpoint.is_active]
    usage = get_current_usage(project)
    base_url = request.build_absolute_uri("/").rstrip("/")
    sample_endpoint = ready_endpoints[0] if ready_endpoints else None
    command = ""
    if sample_endpoint:
        payload = json.dumps(
            {
                "endpoint": str(sample_endpoint.id),
                "event_type": "booking.confirmed",
                "payload": {"booking_id": "BK-1042", "status": "confirmed"},
            },
            separators=(",", ":"),
        )
        command = (
            f"curl -X POST '{base_url}/api/v2/events/' \\\n"
            '  -H "Authorization: Bearer $API_KEY" \\\n'
            "  -H 'Content-Type: application/json' \\\n"
            f"  -d '{payload}'"
        )
    sources = (
        list(
            IncomingSource.objects.filter(project=project).order_by("-created_at")[:30]
        )
        if settings.WEBHOOK_INGRESS_ENABLED
        else []
    )
    go_origin = shopify_ingest_origin(project) if sources else ""
    # The configured origin may retain the historical /go prefix for existing
    # provider callbacks. New v2 callbacks are served at the canonical host root.
    canonical_go_origin = go_origin.removesuffix("/go").rstrip("/") if go_origin else ""
    for source in sources:
        # Django no longer executes webhook ingress. Never advertise a URL
        # unless this exact source is confirmed Go-managed and has a ready origin.
        source.ingest_url = (
            f"{canonical_go_origin}/ingest/v2/{source.id}/"
            if source.uses_go and canonical_go_origin
            else ""
        )
    rules = (
        list(
            EventRoute.objects.select_related("source", "endpoint")
            .filter(source__project=project)
            .order_by("-created_at")[:40]
        )
        if settings.WEBHOOK_INGRESS_ENABLED
        else []
    )
    bindings = (
        list(
            ReferenceBinding.objects.select_related("source", "endpoint")
            .filter(source__project=project)
            .order_by("-created_at")[:40]
        )
        if settings.WEBHOOK_INGRESS_ENABLED
        else []
    )
    reference_keys = (
        list(
            ReferenceRegistrationKey.objects.select_related("source", "endpoint")
            .filter(source__project=project)
            .order_by("-created_at")[:30]
        )
        if settings.WEBHOOK_INGRESS_ENABLED
        else []
    )
    return render(
        request,
        "dashboard/index.html",
        {
            "project": project,
            "projects": projects,
            "membership": membership,
            "can_write": _may_write(membership),
            "can_manage_projects": (
                ROLE_LEVEL[membership.role] >= ROLE_LEVEL[AccountMembership.Role.ADMIN]
            ),
            "endpoints": endpoints,
            "ready_endpoints": ready_endpoints,
            "keys": keys,
            "events": events,
            "active_keys": active_keys,
            "usage": usage,
            "secret": secret,
            "error": error,
            "command": command,
            "ingress_enabled": settings.WEBHOOK_INGRESS_ENABLED,
            "sources": sources,
            "rules": rules,
            "bindings": bindings,
            "reference_keys": reference_keys,
            "sample_endpoint": sample_endpoint,
            "base_url": base_url,
            "invite_handoff_url": take_invite_handoff(request),
        },
    )


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET"])
def console(request):
    project, membership, projects = _select_project(request, allow_empty=True)
    if project is None:
        return _render_empty_console(request)
    return _render_console(request, project, membership, projects)


def _render_empty_console(request, *, error=""):
    workspaces = (
        AccountMembership.objects.select_related("account")
        .filter(
            user=request.user,
            is_active=True,
            account__is_active=True,
            role__in=(AccountMembership.Role.ADMIN, AccountMembership.Role.OWNER),
        )
        .order_by("account__name")
    )
    return render(
        request,
        "dashboard/no_projects.html",
        {
            "workspaces": workspaces,
            "error": error,
            "invite_handoff_url": take_invite_handoff(request),
        },
    )


def _console_action(request, *, action, minimum_role=AccountMembership.Role.DEVELOPER):
    project, membership, projects = _select_project(request)
    if ROLE_LEVEL[membership.role] < ROLE_LEVEL[minimum_role]:
        return HttpResponseForbidden("Insufficient permissions.")
    return action(project, membership, projects)


def _key_expiry(request, *, default=None):
    submitted = request.POST.get("expires_days")
    if submitted is None and default is not None:
        days = default
    else:
        try:
            days = int(submitted if submitted is not None else 90)
        except ValueError, TypeError:
            raise ValueError("Choose a valid key lifetime.") from None
    if days not in KEY_EXPIRY_DAYS:
        raise ValueError("Choose a valid key lifetime.")
    return None if days == 0 else timezone.now() + timedelta(days=days)


def _key_audit(project, user, key, action):
    WorkspaceAuditEvent.objects.create(
        account=project.account,
        actor=user,
        action=action,
        subject=str(key.pk),
        metadata={
            "project_id": str(project.pk),
            "name": key.name,
            "masked_key": key.masked_key,
        },
    )


def _incoming_uuid(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise Http404("Invalid resource ID.") from exc
