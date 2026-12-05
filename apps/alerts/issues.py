"""Failure-notification grouping based on structured, non-sensitive data."""

from django.utils import timezone

from .models import FailureAlertIssueMute


def failure_http_status(event):
    """Do not guess a reason for legacy, transport-only, or unknown failures."""
    code = event.attempts.order_by("-attempt_number").values_list("status_code", flat=True).first()
    return code if code is not None and 300 <= code <= 599 else None


def issue_mute(project_id, destination_id, http_status):
    if http_status is None or destination_id is None:
        return None
    return FailureAlertIssueMute.objects.filter(
        project_id=project_id,
        destination_id=destination_id,
        http_status=http_status,
    ).first()


def is_muted(project_id, destination_id, http_status):
    mute = issue_mute(project_id, destination_id, http_status)
    return mute is not None and (
        mute.ignored or (mute.snoozed_until is not None and mute.snoozed_until > timezone.now())
    )
