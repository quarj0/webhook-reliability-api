"""Read-only project-delivery measurements with explicit denominators.

The cohort is the set of events accepted in a UTC rolling window; all attempts
on those events belong to that cohort. A retry never creates another accepted
event, and this module performs no usage or billing writes.
"""

from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from .models import DeliveryAttempt, Event

ALLOWED_METRIC_WINDOWS = {"1", "7", "30"}


def delivery_window_snapshot(*, project, days: int) -> dict:
    now = timezone.now()
    since = now - timedelta(days=days)
    events = Event.objects.filter(
        endpoint__project=project,
        created_at__gte=since,
        created_at__lte=now,
    )
    counts = events.aggregate(
        total=Count("id"),
        delivered=Count("id", filter=Q(status=Event.Status.DELIVERED)),
        failed=Count("id", filter=Q(status=Event.Status.FAILED)),
        pending=Count(
            "id",
            filter=Q(status__in=[Event.Status.PENDING, Event.Status.DELIVERING]),
        ),
        recovered_after_retry=Count(
            "id",
            filter=Q(status=Event.Status.DELIVERED, attempt_count__gt=1),
        ),
    )
    attempts = DeliveryAttempt.objects.filter(event__in=events)
    attempt_stats = attempts.aggregate(
        total=Count("id"),
        succeeded=Count(
            "id", filter=Q(status_code__gte=200, status_code__lt=300, error=""),
        ),
        timed=Count("id", filter=Q(duration_ms__isnull=False)),
        mean_duration_ms=Avg("duration_ms"),
    )
    terminal = counts["delivered"] + counts["failed"]
    return {
        "project": str(project.pk),
        "window": {
            "days": days,
            "start": since,
            "end": now,
            "timezone": "UTC",
        },
        "events": {
            **counts,
            "terminal_success_rate": (
                round(100 * counts["delivered"] / terminal, 2)
                if terminal else None
            ),
        },
        "attempts": {
            "total": attempt_stats["total"],
            "succeeded": attempt_stats["succeeded"],
            "not_succeeded": attempt_stats["total"] - attempt_stats["succeeded"],
            "with_duration": attempt_stats["timed"],
            "mean_duration_ms": (
                round(attempt_stats["mean_duration_ms"], 2)
                if attempt_stats["mean_duration_ms"] is not None else None
            ),
        },
        "notes": {
            "event_cohort": "Events accepted during the rolling UTC window.",
            "attempt_scope": "Attempts for the selected event cohort, including retries.",
            "terminal_success_rate": (
                "Delivered / (delivered + terminally failed); "
                "pending events are excluded."
            ),
            "billing": "Read-only measurements; not a billing allowance counter.",
        },
    }
