"""Control worker health and retention of pre-cutover history only."""

from celery import shared_task
from django.utils import timezone


@shared_task(ignore_result=True)
def record_worker_heartbeat() -> None:
    """Prove the task pipeline; sample the worker's DB route in idle mode."""
    from django.core.cache import cache

    from config.database_health import database_health

    key = "webhook_delivery_worker_heartbeat"
    try:
        sample = database_health("worker")
        healthy = sample["ok"]
    except Exception:
        healthy = False
    if not healthy:
        # API/Beat may reach PostgreSQL while this worker's private path is down.
        # Do not leave a fresh healthy marker or log connection credentials.
        cache.delete(key)
        return
    cache.set(key, timezone.now().isoformat(), timeout=180)
    cache.set("webhook_delivery_worker_database_sample", sample, timeout=180)


@shared_task(ignore_result=True)
def prune_expired_terminal_events() -> None:
    """Daily terminal-event retention; keep pending and in-flight deliveries."""
    from django.core.management import call_command

    call_command("prune_webhook_data")
    call_command("prune_inbound_messages")
