import logging
import signal
from threading import Event

from django.conf import settings
from django.core.cache import caches
from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections
from django.utils import timezone
from kombu.exceptions import OperationalError as BrokerError
from redis.exceptions import RedisError

from apps.webhooks.delivery_recovery import (
    RECOVERY_HEARTBEAT,
    log_recovery,
    recover_delivery_queue,
)


class Command(BaseCommand):
    help = "Run the independent PostgreSQL-to-Celery delivery recovery loop."

    def handle(self, *args, **options):
        stop = Event()
        heartbeat_cache = caches["delivery_recovery"]
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        while not stop.is_set():
            try:
                close_old_connections()
                recover_delivery_queue()
                heartbeat_cache.set(RECOVERY_HEARTBEAT, timezone.now().isoformat(), timeout=30)
            except (DatabaseError, BrokerError, RedisError, OSError) as exc:
                log_recovery(
                    logging.ERROR, "delivery_recovery_sweep_failed", reason=type(exc).__name__
                )
            finally:
                close_old_connections()
            stop.wait(settings.WEBHOOK_RECOVERY_POLL_SECONDS)
