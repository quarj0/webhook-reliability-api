"""Explicit project creation shared by the control API and developer console."""

from django.conf import settings
from django.db import transaction

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project


@transaction.atomic
def create_project(*, account_id, name, slug):
    project = Project.objects.create(
        account_id=account_id,
        name=name,
        slug=slug,
        monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
    )
    ProjectSubscription.objects.create(
        project=project,
        provider=ProjectSubscription.Provider.DIRECT,
        plan_code="free",
        status=ProjectSubscription.Status.ACTIVE,
    )
    return project
