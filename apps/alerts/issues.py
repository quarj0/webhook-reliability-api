"""Failure-notification grouping based on structured, non-sensitive data."""

from datetime import timedelta

from django.db.models import Exists, OuterRef, Subquery
from django.utils import timezone

from apps.webhooks.models import DeliveryAttempt, Event

from .models import AlertChannelDelivery, FailureAlertIssueMute, FailureAlertOutbox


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


EMAIL_ISSUE_WINDOW = timedelta(minutes=15)


def group_failure_email(outbox, revision, *, fanout=False):
    """Does a recent first notice already cover this known Django HTTP issue?

    Called only from new failure admission under the existing project/workspace
    reservation locks. Use trustworthy delivery outcomes, never response text.
    """
    if outbox.event_id is None or outbox.issue_http_status is None:
        return False
    event = outbox.event
    destination = event.endpoint
    if destination.project_id != outbox.project_id:
        return False
    floor = max(timezone.now() - EMAIL_ISSUE_WINDOW, destination.updated_at)
    states = [
        FailureAlertOutbox.Status.PENDING,
        FailureAlertOutbox.Status.SENDING,
        FailureAlertOutbox.Status.SENT,
    ]
    prior = FailureAlertOutbox.objects.filter(
        project_id=outbox.project_id, event__endpoint_id=destination.pk,
        event__status=Event.Status.FAILED, issue_http_status=outbox.issue_http_status,
        owner_id=outbox.owner_id, recipient_email=outbox.recipient_email,
        status__in=states, created_at__gte=floor,
    ).exclude(pk=outbox.pk)
    if not fanout:
        prior = prior.filter(channel_kind="email", channel_revision=revision)
    else:
        email = AlertChannelDelivery.objects.filter(
            failure_id=OuterRef("pk"), channel_kind="email",
            channel_revision=revision, status__in=states,
        )
        prior = prior.filter(Exists(email))
    # A trustworthy terminal attempt is needed to decide whether a successful
    # delivery happened after the start of the episode.
    last_attempt = DeliveryAttempt.objects.filter(
        event_id=OuterRef("event_id"),
    ).order_by("-attempt_number")
    terminal_at = prior.annotate(
        terminal_status=Subquery(last_attempt.values("status_code")[:1]),
        terminal_at=Subquery(last_attempt.values("created_at")[:1]),
    ).filter(
        terminal_status=outbox.issue_http_status, terminal_at__gte=floor,
    ).order_by("-created_at").values_list("terminal_at", flat=True).first()
    if terminal_at is None:
        return False
    return not Event.objects.filter(
        endpoint=destination, status=Event.Status.DELIVERED, delivered_at__gte=terminal_at,
    ).exists()
