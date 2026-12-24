"""Prove a blocked forward migration rolls back on a disposable PG18 fixture."""

import os
import subprocess
import sys
import time

from django.db import connection, transaction


def require_fixture():
    cfg = connection.settings_dict
    port = str(cfg.get("PORT", ""))
    if not (
        __debug__
        and os.environ.get("R2_LOCAL_SYNTHETIC") == "1"
        and cfg.get("ENGINE") == "django.db.backends.postgresql"
        and cfg.get("NAME") == "r2_legacy_synthetic"
        and cfg.get("USER") == "fixture"
        and cfg.get("HOST") == "127.0.0.1"
        and cfg.get("OPTIONS") == {"sslmode": "disable"}
        and port == os.environ.get("R2_LEGACY_FIXTURE_PORT")
        and port.isascii() and port.isdecimal() and 1024 < int(port) <= 65535
        and not any(key.startswith("PG") for key in os.environ)
    ):
        raise RuntimeError("Only the disposable loopback fixture is permitted")
    with connection.cursor() as cur:
        cur.execute(
            "SELECT current_database(), current_user, current_setting('server_version_num')"
        )
        assert cur.fetchone() == ("r2_legacy_synthetic", "fixture", "180007")
        assert connection.connection.info.hostaddr == "127.0.0.1"


def snapshot():
    with connection.cursor() as cur:
        cur.execute("SELECT app, name, applied FROM django_migrations ORDER BY app, name")
        migrations = cur.fetchall()
        cur.execute(
            "SELECT status FROM controlplane_billingrecord WHERE external_id = %s",
            ["r2-seed"],
        )
        assert cur.fetchone() == ("pending",)
        return migrations


def main():
    require_fixture()
    before = snapshot()
    # A live legacy transaction can hold a lock that conflicts with ALTER TABLE.
    # This connection never takes the migration advisory lock.
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("LOCK TABLE public.controlplane_billingrecord IN ACCESS SHARE MODE")
        started = time.monotonic()
        result = subprocess.run(
            [
                sys.executable, "-B", "manage.py", "shell", "-c",
                "exec(open('scripts/ci/legacy_overlap_atomic_rehearsal.py').read())",
            ],
            capture_output=True, text=True, timeout=120, check=False,
        )
        elapsed = time.monotonic() - started
        if result.returncode == 0 or "canceling statement due to lock timeout" not in result.stderr:
            raise RuntimeError(
                "Expected exact migration lock timeout, not success or unrelated failure"
            )
        assert 4 <= elapsed < 120
    assert snapshot() == before, "Failed migration changed the applied history or seeded billing"
    print(f"PASS: Conflicting legacy transaction aborted migration after {elapsed:.3f}s")
    print("PASS: Original migration history and pending checkout survived the failed transaction")


main()
