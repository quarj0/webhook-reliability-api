"""Hookstride developer console: projects features."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from rest_framework.exceptions import PermissionDenied

from apps.console.common import _render_console, _select_project
from apps.controlplane.access import ROLE_LEVEL
from apps.controlplane.models import AccountMembership
from apps.controlplane.serializers import ProjectCreateSerializer
from apps.projects.creation import provision_project
from apps.webhooks.models import Project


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
        created = provision_project(
            account_id=project.account_id, name=data["name"], slug=data["slug"],
        )
    except PermissionDenied:
        return _render_console(
            request, project, membership, projects,
            error="Free workspaces can have one active project. Upgrade to add more.",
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
