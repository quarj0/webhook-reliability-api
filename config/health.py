import secrets

from django.core.cache import cache
from django.db import connection
from django.http import JsonResponse


def health(request):
    return JsonResponse({"status": "ok"})


def readiness(request):
    checks = {"database": False, "cache": False}

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            checks["database"] = cursor.fetchone()[0] == 1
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
        {"status": "ready" if ready else "not_ready", "checks": checks},
        status=200 if ready else 503,
    )


def operational_status(request):
    """Sanitized monitoring view: ready dependencies plus delivery pipeline."""
    from django.utils.dateparse import parse_datetime
    from django.utils import timezone
    from datetime import timedelta

    upstream = readiness(request)
    try:
        heartbeat = cache.get("webhook_delivery_worker_heartbeat")
        parsed = parse_datetime(heartbeat) if isinstance(heartbeat, str) else None
        working = bool(
            parsed
            and timezone.is_aware(parsed)
            and timedelta(0) <= timezone.now() - parsed < timedelta(seconds=180)
        )
    except Exception:
        working = False

    import json
    checks = json.loads(upstream.content)["checks"]
    checks["delivery_pipeline"] = working
    operational = all(checks.values())
    return JsonResponse(
        {"status": "operational" if operational else "degraded", "checks": checks},
        status=200 if operational else 503,
    )
