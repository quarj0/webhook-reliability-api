from datetime import UTC, datetime, timedelta
from time import time
from unittest.mock import patch

from django.core.cache import cache
from django.db import OperationalError
from django.test import TestCase, override_settings

from apps.webhooks.tasks import record_worker_heartbeat
from config.database_health import database_health


@override_settings(WEBHOOK_DATABASE_IDLE_MODE=True)
class DatabaseIdleModeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.now = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
        clock = patch("config.database_health.timezone.now", return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.addCleanup(cache.clear)

    def test_repeated_external_monitors_and_worker_heartbeats_do_not_repeat_sql(self):
        with self.assertNumQueries(2):
            record_worker_heartbeat.run()
            self.assertEqual(self.client.get("/ready/").status_code, 200)
            for _ in range(8):
                record_worker_heartbeat.run()
                response = self.client.get("/status/")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["database_probe"]["mode"], "sampled")
                self.assertEqual(response.json()["database_probe"]["interval_seconds"], 21600)
        self.clock.return_value = self.now + timedelta(hours=5)
        with self.assertNumQueries(0):
            record_worker_heartbeat.run()
            self.assertEqual(self.client.get("/status/").status_code, 200)
        self.clock.return_value = self.now + timedelta(hours=6)
        with self.assertNumQueries(2):
            record_worker_heartbeat.run()
            self.assertEqual(self.client.get("/status/").status_code, 200)

    def test_failed_sample_is_not_retried_by_every_monitor_or_heartbeat(self):
        with patch("config.database_health.connection.cursor", side_effect=OperationalError):
            self.assertFalse(database_health("worker")["ok"])
        with self.assertNumQueries(0):
            record_worker_heartbeat.run()
            self.assertIsNone(cache.get("webhook_delivery_worker_heartbeat"))
        self.clock.return_value = self.now + timedelta(minutes=1)
        # Advance the actual cache clock to exercise both failed-sample and
        # concurrent-probe lease expiry without clearing a healthy sample.
        with patch("time.time", return_value=time() + 61), self.assertNumQueries(1):
            record_worker_heartbeat.run()
        self.assertIsNotNone(cache.get("webhook_delivery_worker_heartbeat"))

    def test_concurrent_probe_claim_fails_closed_without_duplicate_query(self):
        with (
            patch("config.database_health.cache.add", return_value=False),
            self.assertNumQueries(0),
        ):
            self.assertEqual(database_health("api"), {"ok": False, "checked_at": None})

    def test_database_switch_invalidates_the_previous_primary_sample(self):
        database_health("api")
        from django.conf import settings

        changed = {**settings.DATABASES["default"], "HOST": "new-primary.example.test"}
        with patch.dict(settings.DATABASES, {"default": changed}), self.assertNumQueries(1):
            self.assertTrue(database_health("api")["ok"])

    def test_missing_worker_sample_never_reports_operational(self):
        cache.set("webhook_delivery_worker_heartbeat", self.now.isoformat(), timeout=180)
        response = self.client.get("/status/")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json()["checks"]["delivery_pipeline"])
        self.assertIsNone(response.json()["database_probe"]["checked_at"])

    @override_settings(WEBHOOK_DATABASE_IDLE_MODE=False)
    def test_default_mode_keeps_live_failure_detection(self):
        with self.assertNumQueries(3):
            database_health("api")
            database_health("api")
            record_worker_heartbeat.run()
