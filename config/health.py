import json
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.webhooks.delivery_recovery import RECOVERY_HEARTBEAT

from .database_health import database_health


def health(request):
    return JsonResponse({"status": "ok"})


def readiness(request):
    checks = {"database": False, "cache": False}
    database = {"ok": False, "checked_at": None}
    try:
        database = database_health("api")
        checks["database"] = database["ok"]
    except Exception:
        checks["database"] = False

    try:
        key = f"readiness:{secrets.token_hex(8)}"
        cache.set(key, "ok", timeout=10)
        checks["cache"] = cache.get(key) == "ok"
        cache.delete(key)
    except Exception:
        checks["cache"] = False

    ready = all(checks.values())
    return JsonResponse(
        {
            "status": "ready" if ready else "not_ready",
            "checks": checks,
            "database_probe": {
                "mode": "sampled" if settings.WEBHOOK_DATABASE_IDLE_MODE else "live",
                "checked_at": database["checked_at"],
                "interval_seconds": (
                    settings.WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS
                    if settings.WEBHOOK_DATABASE_IDLE_MODE else 0
                ),
            },
        },
        status=200 if ready else 503,
    )


def operational_status(request):
    """Sanitized monitoring view: ready dependencies plus delivery pipeline."""
    upstream = readiness(request)
    working = _fresh_heartbeat("webhook_delivery_worker_heartbeat", 180)

    upstream_data = json.loads(upstream.content)
    if settings.WEBHOOK_DATABASE_IDLE_MODE:
        try:
            worker_sample = cache.get("webhook_delivery_worker_database_sample") or {}
            timestamps = [
                upstream_data["database_probe"]["checked_at"],
                worker_sample.get("checked_at"),
            ]
            upstream_data["database_probe"]["checked_at"] = (
                min(timestamps) if all(timestamps) else None
            )
            working = working and bool(worker_sample.get("ok"))
        except Exception:
            working = False
            upstream_data["database_probe"]["checked_at"] = None
    checks = upstream_data["checks"]
    checks["delivery_pipeline"] = working
    if settings.WEBHOOK_INDEPENDENT_RECOVERY:
        checks["delivery_recovery"] = _fresh_heartbeat(RECOVERY_HEARTBEAT, 30)
    operational = all(checks.values())
    return JsonResponse(
        {
            "status": "operational" if operational else "degraded",
            "checks": checks,
            "database_probe": upstream_data["database_probe"],
        },
        status=200 if operational else 503,
    )


def _fresh_heartbeat(key, max_age_seconds):
    try:
        heartbeat = cache.get(key)
        parsed = parse_datetime(heartbeat) if isinstance(heartbeat, str) else None
        return bool(
            parsed
            and timezone.is_aware(parsed)
            and timedelta(0) <= timezone.now() - parsed < timedelta(seconds=max_age_seconds)
        )
    except Exception:
        return False
