"""Included notification admission, shared by all existing email producers."""

from datetime import timezone as dt_timezone

from django.utils import timezone

from .models import FailureAlertRateWindow, ProjectAlertPolicy

DEFAULT_PER_PROJECT_HOUR = 1
MAX_PER_PROJECT_HOUR = 5


def included_limit(project_id):
    return ProjectAlertPolicy.objects.filter(project_id=project_id).values_list(
        "included_per_hour", flat=True,
    ).first() or DEFAULT_PER_PROJECT_HOUR


def locked_policy(project_id):
    # Caller must hold an atomic transaction. Always lock policy before window.
    policy, _ = ProjectAlertPolicy.objects.select_for_update().get_or_create(
        project_id=project_id,
    )
    return policy


def locked_window(project_id):
    policy = locked_policy(project_id)
    window_start = timezone.now().astimezone(dt_timezone.utc).replace(
        minute=0, second=0, microsecond=0,
    )
    counter, _ = FailureAlertRateWindow.objects.select_for_update().get_or_create(
        project_id=project_id, window_start=window_start,
    )
    return counter, policy.included_per_hour
