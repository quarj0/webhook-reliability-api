"""Database health samples, optionally shared across an idle probe window."""

import hashlib

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, connection
from django.utils import timezone


def database_health(scope):
    now = timezone.now()
    sampled = {"ok": False, "checked_at": None}
    idle = settings.WEBHOOK_DATABASE_IDLE_MODE
    if idle:
        interval = settings.WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS
        # A retained Redis sample from the previous primary must never describe
        # a newly configured database. No identity/credential leaves the cache.
        db = settings.DATABASES["default"]
        identity = hashlib.sha256(
            repr(
                (
                    db.get("HOST"),
                    db.get("PORT"),
                    db.get("NAME"),
                    db.get("USER"),
                    db.get("OPTIONS", {}).get("hostaddr"),
                )
            ).encode()
        ).hexdigest()[:24]
        bucket = int(now.timestamp()) // interval
        key = f"database-health:{scope}:{identity}:{bucket}"
        timeout = interval + 60
        cached = cache.get(key)
        if cached is not None:
            return cached
        # Bound concurrent cold probes and allow recovery if the probing process
        # dies. Successful samples stay cached for the whole window; a failure
        # is retried after one minute so readiness cannot stay stuck for hours.
        if not cache.add(key + ":claimed", True, timeout=60):
            return sampled

    sampled["checked_at"] = now.isoformat()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            sampled["ok"] = cursor.fetchone() == (1,)
    except DatabaseError:
        pass
    if idle:
        cache.set(key, sampled, timeout=timeout if sampled["ok"] else 60)
    return sampled
