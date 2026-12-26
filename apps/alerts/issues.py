"""Failure-notification grouping based on structured, non-sensitive data."""

from django.utils import timezone

from apps.webhooks.models import Endpoint

from .models import FailureAlertIssueMute


def failure_http_status(event):
    """Do not guess a reason for legacy, transport-only, or unknown failures."""
    code = event.terminal_http_failure_status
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


def outbox_issue_muted(outbox):
    # Go notices carry an immutable exact destination when the newer feed was
    # available. Never deliver a queued notice after that destination is gone
    # or has been paused, and never dereference the absent Django Event.
    if outbox.go_destination_id is not None and not Endpoint.objects.filter(
        pk=outbox.go_destination_id, project_id=outbox.project_id, is_active=True,
    ).exists():
        return True
    if outbox.http_issue_status is None:
        return False
    return is_muted(outbox.project_id, outbox.issue_destination_id, outbox.http_issue_status)
