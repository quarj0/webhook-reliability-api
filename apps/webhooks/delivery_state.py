"""Database predicates shared by dispatch, recovery, and the dashboard."""

from django.db.models import Q

from .models import Event


def due_pending(now):
    return Q(status=Event.Status.PENDING) & (
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)
    )


def interrupted(now):
    return Q(status=Event.Status.DELIVERING) & (
        Q(delivery_lease_until__isnull=True)
        | Q(delivery_lease_until__lte=now)
        | Q(delivery_lease_id__isnull=True)
    )


def acknowledged_attempt(event):
    # Receiver response headers are conclusive even if the optional preview
    # failed or a legacy worker classified that preview failure as an attempt failure.
    return (
        event.attempts.filter(status_code__gte=200, status_code__lt=300)
        .order_by("-attempt_number")
        .first()
    )
