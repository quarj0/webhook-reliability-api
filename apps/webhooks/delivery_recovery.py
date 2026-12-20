"""Publish due database work independently of the Celery consumer and Beat."""

import json
import logging
from contextlib import contextmanager
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone
from kombu.exceptions import OperationalError as BrokerError
from redis.exceptions import RedisError

from .delivery_holds import without_runtime_holds
from .delivery_state import due_pending, interrupted
from .models import Event

logger = logging.getLogger(__name__)
RECOVERY_HEARTBEAT = "webhook_delivery_recovery_heartbeat"
PUBLISH_COOLDOWN = timedelta(seconds=60)


def log_recovery(level, action, **fields):
    # Only fixed classifications, event IDs, and numeric measurements may be passed here.
    logger.log(level, "%s", json.dumps({"action": action, **fields}))


@contextmanager
def _bounded_recovery_transaction():
    with transaction.atomic():
        if connection.vendor == "postgresql":
            # Set limits inside the transaction so pooled deployments don't
            # need to forward an optional libpq startup parameter.
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('statement_timeout', '5s', true), "
                    "set_config('lock_timeout', '2s', true)"
                )
        yield


def recover_delivery_queue(*, project_id=None, limit=None):
    """Reserve wakeups in PostgreSQL, then publish without holding database locks."""
    from .tasks import deliver_event

    now = timezone.now()
    cutoff = now + PUBLISH_COOLDOWN
    limit = limit or settings.WEBHOOK_RECONCILE_BATCH_SIZE
    base = without_runtime_holds(Event.objects)
    if project_id is not None:
        base = base.filter(endpoint__project_id=project_id)

    with _bounded_recovery_transaction():
        available = base.filter(
            Q(delivery_publish_after__isnull=True) | Q(delivery_publish_after__lte=now)
        )
        if connection.features.has_select_for_update_skip_locked:
            available = available.select_for_update(of=("self",), skip_locked=True)

        stale = list(
            available.filter(interrupted(now))
            .order_by(Coalesce("delivery_lease_until", "created_at"), "id")
            .values_list("id", "delivery_lease_until", "created_at")[:limit]
        )
        # Keep a share of every sweep for ready work during a stale backlog.
        reserved_for_stale = max(1, limit // 2)
        pending = list(
            available.filter(due_pending(now))
            .order_by(Coalesce("next_attempt_at", "created_at"), "id")
            .values_list("id", "next_attempt_at", "created_at")[
                : max(limit - reserved_for_stale, limit - len(stale))
            ]
        )
        stale = stale[: limit - len(pending)]
        jobs = [(pk, at or created, True) for pk, at, created in stale]
        jobs.extend((pk, at or created, False) for pk, at, created in pending)
        Event.objects.filter(pk__in=[pk for pk, _, _ in jobs]).update(delivery_publish_after=cutoff)

    if not jobs:
        return 0

    published = 0
    try:
        with deliver_event.app.connection_for_write(
            connect_timeout=3,
            transport_options={"socket_connect_timeout": 3, "socket_timeout": 3, "max_retries": 0},
        ) as broker:
            producer = broker.Producer()
            for event_id, _, _ in jobs:
                deliver_event.apply_async(args=(str(event_id),), producer=producer, retry=False)
                published += 1
    except (BrokerError, RedisError, OSError) as exc:
        # A timeout may mean Redis received the wakeup. Duplicates are fenced.
        unconfirmed = [pk for pk, _, _ in jobs[published:]]
        log_recovery(
            logging.ERROR,
            "delivery_recovery_publish_failed",
            reason=type(exc).__name__,
            unconfirmed=len(unconfirmed),
            published=published,
        )
        try:
            with _bounded_recovery_transaction():
                Event.objects.filter(
                    pk__in=unconfirmed, delivery_publish_after=cutoff,
                ).update(delivery_publish_after=None)
        except DatabaseError as cleanup_exc:
            # Unreleased reservations become eligible when the cooldown expires.
            log_recovery(
                logging.WARNING,
                "delivery_recovery_cleanup_failed",
                reason=type(cleanup_exc).__name__,
                unconfirmed=len(unconfirmed),
            )
        raise

    log_recovery(
        logging.INFO,
        "delivery_recovery_published",
        published=published,
        interrupted=sum(stale_job for _, _, stale_job in jobs),
        oldest_wait_seconds=max(0, round(max((now - at).total_seconds() for _, at, _ in jobs), 3)),
    )
    return published
