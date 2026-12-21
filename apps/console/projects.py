"""Hookstride developer console: projects features."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.console.common import _render_console, _render_empty_console, _select_project
from apps.controlplane.access import ROLE_LEVEL, get_project_membership
from apps.controlplane.models import AccountMembership
from apps.controlplane.serializers import ProjectCreateSerializer
from apps.projects.creation import create_project as provision_project
from apps.projects.deletion import deactivate_project


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_project(request):
    project = None
    if request.POST.get("account_id") is not None:
        account_id = request.POST.get("account_id")
    else:
        project, membership, projects = _select_project(request)
        account_id = project.account_id

    def invalid(message):
        if project is None:
            return _render_empty_console(request, error=message)
        return _render_console(request, project, membership, projects, error=message)

    serializer = ProjectCreateSerializer(
        data={
            "account_id": account_id,
            "name": request.POST.get("name", "").strip(),
        }
    )
    if not serializer.is_valid():
        return invalid("Select a workspace and enter a valid project name.")
    data = serializer.validated_data
    membership = get_object_or_404(
        AccountMembership,
        account_id=data["account_id"],
        user=request.user,
        is_active=True,
        account__is_active=True,
    )
    if ROLE_LEVEL[membership.role] < ROLE_LEVEL[AccountMembership.Role.ADMIN]:
        return HttpResponseForbidden("Insufficient permissions.")
    try:
        created = provision_project(
            account_id=membership.account_id, name=data["name"], slug=data["slug"]
        )
    except IntegrityError:
        return invalid("This project already exists.")
    except PermissionDenied as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            detail = detail.get("detail", detail)
        return HttpResponseForbidden(str(detail))
    messages.success(request, "Project created.")
    return redirect(f"/app/?project={created.id}")


@never_cache
@login_required(login_url="console-login")
@require_POST
def delete_project(request, project_id):
    project, membership = get_project_membership(request.user, project_id)
    if membership.role != AccountMembership.Role.OWNER:
        return HttpResponseForbidden("Insufficient permissions.")
    try:
        deactivate_project(
            project=project, actor=request.user,
            confirmation_name=request.POST.get("confirmation_name"),
        )
    except ValidationError:
        messages.error(request, "Enter the exact project name to delete it.")
        return redirect(f"/app/?project={project.id}")
    except PermissionDenied:
        return HttpResponseForbidden("Insufficient permissions.")
    messages.success(request, "Project deleted.")
    return redirect("console")


# An explicit duration allows the operator to choose without exposing an
# unbounded server-configurable lifetime. Zero means no expiration and is an
# intentional user selection, never the default.
