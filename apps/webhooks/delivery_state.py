"""Read-only dashboard predicates for retained legacy events."""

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
