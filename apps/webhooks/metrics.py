"""Read-only project-delivery measurements with explicit denominators.

The cohort is the set of events accepted in a UTC rolling window; all attempts
on those events belong to that cohort. A retry never creates another accepted
event, and this module performs no usage or billing writes.
"""

from datetime import UTC, timedelta
from math import ceil

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Min, Q
from django.db.models.functions import Coalesce, TruncDay, TruncHour
from django.utils import timezone

from apps.events.observation import observation_serving

from .delivery_failure import SIGNING_KEY_UNAVAILABLE
from .delivery_state import due_pending, interrupted
from .models import DeliveryAttempt, Event

ALLOWED_METRIC_WINDOWS = {"1", "7", "30"}


def _queue_snapshot(*, project, now) -> dict:
    pending = Q(status=Event.Status.PENDING)
    due = due_pending(now)
    delivering = Q(status=Event.Status.DELIVERING)
    expired = interrupted(now)
    work = Event.objects.filter(endpoint__project=project).filter(
        pending | delivering | Q(status=Event.Status.FAILED),
    )
    stats = work.aggregate(
        retrying=Count("id", filter=(pending | delivering) & Q(attempt_count__gt=0)),
        failed=Count("id", filter=Q(status=Event.Status.FAILED)),
        pending=Count("id", filter=pending),
        due_pending=Count("id", filter=due),
        delivering=Count("id", filter=delivering),
        expired_leases=Count("id", filter=expired),
        blocked_credentials=Count(
            "id", filter=pending & Q(last_error=SIGNING_KEY_UNAVAILABLE)
        ),
        oldest_pending=Min("created_at", filter=pending),
        oldest_due=Min(Coalesce("next_attempt_at", "created_at"), filter=due),
        oldest_expired=Min(
            Coalesce("delivery_lease_until", "created_at"), filter=expired
        ),
    )

    def age(value):
        return round(max(0, (now - value).total_seconds()), 2) if value else None

    return {
        "retrying": stats["retrying"],
        "failed": stats["failed"],
        "pending": stats["pending"],
        "due_pending": stats["due_pending"],
        "scheduled_pending": stats["pending"] - stats["due_pending"],
        "delivering": stats["delivering"],
        "active_leases": stats["delivering"] - stats["expired_leases"],
        "expired_leases": stats["expired_leases"],
        "blocked_credentials": stats["blocked_credentials"],
        "oldest_pending_age_seconds": age(stats["oldest_pending"]),
        "oldest_due_wait_seconds": age(stats["oldest_due"]),
        "oldest_expired_lease_age_seconds": age(stats["oldest_expired"]),
    }


def delivery_window_snapshot(*, project, days: int) -> dict:
    now = timezone.now()
    since = now - timedelta(days=days)
    events = Event.objects.filter(
        endpoint__project=project,
        created_at__gte=since,
        created_at__lte=now,
    )
    # Bucket by acceptance timestamp and current status, not retry/attempt time.
    # Both edge buckets may be partial because the reporting window is rolling.
    hourly = days == 1
    interval = timedelta(hours=1) if hourly else timedelta(days=1)
    truncate = TruncHour if hourly else TruncDay
    rows = events.annotate(bucket_start=truncate("created_at", tzinfo=UTC)).values(
        "bucket_start",
    ).annotate(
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
    ).order_by("bucket_start")
    counters = ("total", "delivered", "failed", "pending", "recovered_after_retry")
    counts = dict.fromkeys(counters, 0)
    points_by_start = {}
    for row in rows:
        for field in counters:
            counts[field] += row[field]
        points_by_start[row["bucket_start"]] = row
    current = since.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    if not hourly:
        current = current.replace(hour=0)
    buckets = []
    while current <= now:
        row = points_by_start.get(current)
        buckets.append({
            "start": current,
            **{field: row[field] if row is not None else 0 for field in counters[:-1]},
        })
        current += interval
    attempts = DeliveryAttempt.objects.filter(event__in=events)
    attempt_stats = attempts.aggregate(
        total=Count("id"),
        succeeded=Count(
            "id", filter=Q(status_code__gte=200, status_code__lt=300, error=""),
        ),
        timed=Count("id", filter=Q(duration_ms__isnull=False)),
        mean_duration_ms=Avg("duration_ms"),
        mean_internal_pre_dispatch_ms=Avg("internal_pre_dispatch_ms"),
        mean_receiver_response_ms=Avg("receiver_response_ms"),
        with_receiver_response=Count("receiver_response_ms"),
    )
    completed = events.filter(status=Event.Status.DELIVERED, delivered_at__isnull=False)
    completed = completed.annotate(
        elapsed=ExpressionWrapper(
            F("delivered_at") - F("created_at"), output_field=DurationField(),
        ),
    ).filter(elapsed__gte=timedelta(0)).order_by("elapsed")
    complete_count = completed.count()
    rank = ceil(complete_count * 0.95)
    elapsed = (
        completed.values_list("elapsed", flat=True)[rank - 1:rank].first()
        if rank else None
    )
    end_to_end_p95_ms = round(elapsed.total_seconds() * 1000, 2) if elapsed is not None else None
    terminal = counts["delivered"] + counts["failed"]
    queue = _queue_snapshot(project=project, now=now)
    return {
        "project": str(project.pk),
        **observation_serving(now),
        "window": {
            "days": days,
            "start": since,
            "end": now,
            "timezone": "UTC",
        },
        "events": {
            **counts,
            "end_to_end_p95_ms": end_to_end_p95_ms,
            "terminal_success_rate": (
                round(100 * counts["delivered"] / terminal, 2)
                if terminal else None
            ),
        },
        "trend": {"interval": "hour" if hourly else "day", "buckets": buckets},
        "attempts": {
            "total": attempt_stats["total"],
            "succeeded": attempt_stats["succeeded"],
            "not_succeeded": attempt_stats["total"] - attempt_stats["succeeded"],
            "with_duration": attempt_stats["timed"],
            "with_receiver_response": attempt_stats["with_receiver_response"],
            "mean_internal_pre_dispatch_ms": (
                round(attempt_stats["mean_internal_pre_dispatch_ms"], 2)
                if attempt_stats["mean_internal_pre_dispatch_ms"] is not None else None
            ),
            "mean_receiver_response_ms": (
                round(attempt_stats["mean_receiver_response_ms"], 2)
                if attempt_stats["mean_receiver_response_ms"] is not None else None
            ),
            "mean_duration_ms": (
                round(attempt_stats["mean_duration_ms"], 2)
                if attempt_stats["mean_duration_ms"] is not None else None
            ),
        },
        "queue": queue,
        "notes": {
            "event_cohort": "Events accepted during the rolling UTC window.",
            "attempt_scope": "Attempts for the selected event cohort, including retries.",
            "terminal_success_rate": (
                "Delivered / (delivered + terminally failed); "
                "pending events are excluded."
            ),
            "billing": "Read-only measurements; not a billing allowance counter.",
            "queue_scope": (
                "All current pending and delivering events in this project, "
                "including events accepted before the selected window. "
                "Due wait begins at next_attempt_at, or acceptance for a first send; "
                "expired lease age begins at lease expiry, or acceptance if missing."
            ),
        },
    }
