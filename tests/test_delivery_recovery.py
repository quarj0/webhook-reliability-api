import json
import uuid
from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch

import httpx
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from kombu.exceptions import OperationalError

from apps.webhooks.delivery_recovery import RECOVERY_HEARTBEAT, recover_delivery_queue
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import deliver_event


class DeliveryRecoveryTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(account=self.account, name="Test", slug="test")
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Destination", url="https://example.com/events",
        )

    def event(self, status=Event.Status.PENDING, **fields):
        return Event.objects.create(
            endpoint=self.endpoint, event_type="webhook.test", payload={}, status=status, **fields,
        )

    @patch.object(deliver_event, "apply_async")
    def test_redis_failure_releases_only_unconfirmed_wakeups(self, publish):
        first = self.event()
        second = self.event()
        publish.side_effect = [None, OperationalError("fixture-only secret")]
        with self.assertLogs("apps.webhooks.delivery_recovery") as log, self.assertRaises(
            OperationalError,
        ):
            recover_delivery_queue()
        self.assertNotIn("fixture-only secret", "\n".join(log.output))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNotNone(first.delivery_publish_after)
        self.assertIsNone(second.delivery_publish_after)
        publish.reset_mock(side_effect=True)
        self.assertEqual(recover_delivery_queue(), 1)
        self.assertEqual(publish.call_args.kwargs["args"], (str(second.pk),))
        self.assertEqual(recover_delivery_queue(), 0)
        self.assertEqual(Event.objects.filter(attempt_count=0, status="pending").count(), 2)

    @patch.object(deliver_event, "apply_async")
    def test_stale_delivery_does_not_wait_behind_pending_backlog(self, publish):
        due = [self.event() for _ in range(4)]
        stale = self.event(
            Event.Status.DELIVERING, delivery_lease_id=uuid.uuid4(),
            delivery_lease_until=timezone.now() - timedelta(seconds=5),
        )
        self.assertEqual(recover_delivery_queue(limit=2), 2)
        self.assertEqual(
            [call.kwargs["args"] for call in publish.call_args_list],
            [(str(stale.pk),), (str(due[0].pk),)],
        )
        self.assertEqual(recover_delivery_queue(limit=2), 2)
        self.assertNotIn(
            (str(stale.pk),), [call.kwargs["args"] for call in publish.call_args_list[2:]],
        )

    @patch("apps.webhooks.tasks.stream_delivery")
    def test_interrupted_delivery_with_persisted_acknowledgment_is_never_sent(self, stream):
        event = self.event(
            Event.Status.DELIVERING, delivery_lease_id=uuid.uuid4(),
            delivery_lease_until=timezone.now() - timedelta(seconds=10),
        )
        attempt = DeliveryAttempt.objects.create(
            event=event, attempt_number=1, status_code=202, error="Legacy preview timeout.",
        )
        deliver_event.run(str(event.pk))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.DELIVERED)
        self.assertEqual(event.delivered_at, attempt.created_at)
        self.assertEqual(event.attempt_count, 1)
        self.assertEqual(event.attempts.count(), 1)
        self.assertFalse(UsageMonthly.objects.exists())
        stream.assert_not_called()

    @override_settings(WEBHOOK_MAX_ATTEMPTS=2)
    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_proxy_interruption_does_not_exhaust_last_retry(self, stream, validate):
        event = self.event(attempt_count=1)
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=503)
        stream.side_effect = httpx.ProxyError("502 proxy message with credentials")
        with self.assertLogs("apps.webhooks.delivery_recovery", level="WARNING") as log:
            deliver_event.run(str(event.pk))
        self.assertNotIn("credentials", "\n".join(log.output))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.PENDING)
        self.assertEqual(event.attempt_count, 1)
        self.assertEqual(event.attempts.count(), 1)
        self.assertGreater(event.next_attempt_at, timezone.now())

        Event.objects.filter(pk=event.pk).update(next_attempt_at=timezone.now())
        stream.side_effect = None
        response = Mock(status_code=503, headers={})
        response.iter_bytes.return_value = []
        stream.return_value.__enter__.return_value = response
        deliver_event.run(str(event.pk))
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertEqual(event.attempt_count, 2)
        self.assertEqual(event.attempts.count(), 2)
        self.assertIsNone(event.next_attempt_at)
        self.assertEqual(stream.call_args.kwargs["headers"]["X-Webhook-Id"], str(event.pk))

    @patch.object(deliver_event, "apply_async")
    def test_incident_report_is_scoped_read_only_and_classified(self, publish):
        destination_failure = self.event(Event.Status.FAILED, attempt_count=1)
        DeliveryAttempt.objects.create(
            event=destination_failure, attempt_number=1, status_code=401,
        )
        self.event(Event.Status.FAILED, last_error="Destination signing key unavailable.")
        self.event(Event.Status.FAILED, last_error="secret in a legacy error field")
        other_project = Project.objects.create(account=self.account, name="Other", slug="other")
        other_endpoint = Endpoint.objects.create(
            project=other_project, name="Other", url="https://example.com/other",
        )
        other = Event.objects.create(
            endpoint=other_endpoint, event_type="webhook.test", payload={}, status="failed",
        )
        stale = self.event(Event.Status.DELIVERING)
        self.event(Event.Status.DELIVERED)
        output = StringIO()
        call_command("reconcile_deliveries", project=self.project.pk, stdout=output)
        report = json.loads(output.getvalue())
        self.assertEqual(report["failed_total"], 3)
        self.assertEqual(report["reported_failures_by_class"], {
            "http_response": 1, "hookstride_infrastructure": 1, "transport_or_unknown": 1,
        })
        self.assertEqual(report["queue"]["expired_leases"], 1)
        self.assertEqual(report["interrupted_sample"], [{"id": str(stale.pk), "attempt_count": 0}])
        self.assertNotIn(str(other.pk), output.getvalue())
        self.assertNotIn("secret in a legacy error field", output.getvalue())
        publish.assert_not_called()

        call_command("reconcile_deliveries", project=self.project.pk, publish_due=True,
                     stdout=StringIO())
        publish.assert_called_once()
        self.assertEqual(publish.call_args.kwargs["args"], (str(stale.pk),))

    @override_settings(WEBHOOK_INDEPENDENT_RECOVERY=True)
    def test_status_alerts_if_independent_recovery_stops(self):
        cache.set("webhook_delivery_worker_heartbeat", timezone.now().isoformat())
        cache.delete(RECOVERY_HEARTBEAT)
        failed = self.client.get("/status/")
        self.assertEqual(failed.status_code, 503)
        self.assertFalse(failed.json()["checks"]["delivery_recovery"])
        cache.set(RECOVERY_HEARTBEAT, timezone.now().isoformat())
        healthy = self.client.get("/status/")
        self.assertEqual(healthy.status_code, 200)
        self.assertTrue(healthy.json()["checks"]["delivery_recovery"])
