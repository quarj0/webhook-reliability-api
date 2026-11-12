from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.db import OperationalError
from django.test import TestCase
from django.utils import timezone

from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.tasks import (
    prune_expired_terminal_events,
    record_worker_heartbeat,
)


class BackgroundOperationsTests(TestCase):
    def setUp(self):
        cache.delete("webhook_delivery_worker_heartbeat")

    def tearDown(self):
        cache.delete("webhook_delivery_worker_heartbeat")

    def test_status_is_degraded_until_scheduler_and_worker_complete_heartbeat(self):
        response = self.client.get("/status/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "degraded")
        self.assertTrue(response.json()["checks"]["database"])
        self.assertTrue(response.json()["checks"]["cache"])
        self.assertFalse(response.json()["checks"]["delivery_pipeline"])

        record_worker_heartbeat.run()
        healthy = self.client.get("/status/")
        self.assertEqual(healthy.status_code, 200)
        self.assertEqual(healthy.json()["status"], "operational")
        self.assertTrue(healthy.json()["checks"]["delivery_pipeline"])

    def test_stale_worker_heartbeat_reports_degraded_without_affecting_readiness(self):
        cache.set(
            "webhook_delivery_worker_heartbeat",
            (timezone.now() - timedelta(minutes=4)).isoformat(),
            timeout=180,
        )
        self.assertEqual(self.client.get("/status/").status_code, 503)
        self.assertEqual(self.client.get("/ready/").status_code, 200)

    def test_worker_database_failure_clears_healthy_marker_even_when_api_db_is_ready(self):
        record_worker_heartbeat.run()
        with patch(
            "apps.webhooks.tasks.connection.cursor",
            side_effect=OperationalError("fixture connection unavailable"),
        ):
            record_worker_heartbeat.run()
        self.assertIsNone(cache.get("webhook_delivery_worker_heartbeat"))
        response = self.client.get("/status/")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["checks"]["database"])
        self.assertTrue(response.json()["checks"]["cache"])
        self.assertFalse(response.json()["checks"]["delivery_pipeline"])

    def test_scheduler_has_heartbeat_and_daily_retention(self):
        schedule = settings.CELERY_BEAT_SCHEDULE
        self.assertEqual(schedule["verify-delivery-worker-heartbeat"]["schedule"], 60.0)
        self.assertEqual(schedule["prune-expired-terminal-events"]["schedule"], 86400)

    @patch("django.core.management.call_command")
    def test_retention_task_calls_existing_safe_prune_command(self, command):
        prune_expired_terminal_events.run()
        self.assertEqual(command.call_count, 2)
        command.assert_any_call("prune_webhook_data")
        command.assert_any_call("prune_inbound_messages")

    def test_retention_does_not_delete_active_events(self):
        account = Account.objects.create(name="Retention", slug="retention-ops")
        project = Project.objects.create(
            account=account, name="Production", slug="production"
        )
        endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://example.com/webhooks"
        )
        terminal = Event.objects.create(
            endpoint=endpoint,
            event_type="completed",
            payload={},
            status=Event.Status.DELIVERED,
        )
        pending = Event.objects.create(
            endpoint=endpoint,
            event_type="pending",
            payload={},
            status=Event.Status.PENDING,
        )
        old_date = timezone.now() - timedelta(days=60)
        Event.objects.filter(id__in=[terminal.id, pending.id]).update(
            created_at=old_date
        )

        prune_expired_terminal_events.run()

        self.assertFalse(Event.objects.filter(pk=terminal.pk).exists())
        self.assertTrue(Event.objects.filter(pk=pending.pk).exists())
