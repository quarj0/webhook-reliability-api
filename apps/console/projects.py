"""Hookstride developer console: projects features."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.console.common import _render_console, _select_project
from apps.controlplane.access import ROLE_LEVEL
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.controlplane.serializers import ProjectCreateSerializer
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
