import uuid
from datetime import timedelta
from unittest.mock import Mock, call, patch

from celery.exceptions import Retry
from django.conf import settings
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import (
    _backoff_seconds,
    _delivery_lease_seconds,
    _is_retryable_status,
    _retry_after_seconds,
    _signature,
    deliver_event,
    reconcile_delivery_queue,
)


class DeliveryTaskTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(
            account=account,
            name="Production",
            slug="production",
        )

    def make_event(self):
        endpoint = Endpoint.objects.create(
            project=self.project,
            name="Example",
            url="https://example.com/webhooks",
        )
        return Event.objects.create(
            endpoint=endpoint,
            event_type="payment.completed",
            payload={"payment_id": "pay_123"},
        )

    def set_stream_response(self, stream, *, status_code=200, body=b"ok", headers=None):
        response = Mock(status_code=status_code, headers=headers or {})
        response.iter_bytes.return_value = [body]
        stream.return_value.__enter__.return_value = response
        return response

    def test_worker_claim_locks_only_event_row_on_postgresql(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row-lock semantics")
        event = self.make_event()
        event.status = Event.Status.DELIVERED
        event.save(update_fields=["status"])
        with CaptureQueriesContext(connection) as queries:
            deliver_event.run(str(event.pk))
        claims = [
            query["sql"] for query in queries.captured_queries if "FOR UPDATE" in query["sql"]
        ]
        self.assertEqual(len(claims), 1)
        table = connection.ops.quote_name(Event._meta.db_table)
        self.assertIn(f"FOR UPDATE OF {table}", claims[0])
        self.assertNotIn(f"FOR UPDATE OF {table},", claims[0])

    def test_backoff_schedule_is_bounded(self):
        self.assertEqual(_backoff_seconds(1), 30)
        self.assertEqual(_backoff_seconds(2), 120)
        self.assertEqual(_backoff_seconds(3), 600)
        self.assertEqual(_backoff_seconds(99), 21600)

    @override_settings(
        WEBHOOK_DELIVERY_LEASE_SECONDS=10,
        WEBHOOK_REQUEST_TIMEOUT_SECONDS=20,
    )
    def test_delivery_lease_exceeds_http_timeout_with_margin(self):
        self.assertEqual(_delivery_lease_seconds(), 35)

    def test_retryable_status_classification(self):
        self.assertTrue(_is_retryable_status(408))
        self.assertTrue(_is_retryable_status(429))
        self.assertTrue(_is_retryable_status(500))
        self.assertTrue(_is_retryable_status(503))
        self.assertFalse(_is_retryable_status(400))
        self.assertFalse(_is_retryable_status(401))
        self.assertFalse(_is_retryable_status(404))

    def test_retry_after_seconds_header(self):
        response = Mock(headers={"Retry-After": "90"})
        self.assertEqual(_retry_after_seconds(response), 90)

    def test_signature_is_deterministic(self):
        body = b'{"hello":"world"}'
        first = _signature("secret", "123", body)
        second = _signature("secret", "123", body)

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("v1="))

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_receiver_response_time_excludes_pre_dispatch_processing(self, stream, validate_url):
        event = self.make_event()
        response = self.set_stream_response(stream, status_code=204)
        clock = 100.0

        def validate(*args, **kwargs):
            nonlocal clock
            clock += 0.250

        def receive_headers():
            nonlocal clock
            clock += 0.750
            return response

        validate_url.side_effect = validate
        stream.return_value.__enter__.side_effect = receive_headers
        with patch("apps.webhooks.tasks.time.monotonic", side_effect=lambda: clock):
            deliver_event.run(str(event.id))

        attempt = event.attempts.get()
        self.assertEqual(attempt.internal_pre_dispatch_ms, 250)
        self.assertEqual(attempt.receiver_response_ms, 750)
        self.assertEqual(attempt.duration_ms, 1000)

    @patch("apps.webhooks.tasks.httpx.stream")
    def test_active_delivery_lease_defers_duplicate_worker(self, stream):
        event = self.make_event()
        event.status = Event.Status.DELIVERING
        event.delivery_lease_id = uuid.uuid4()
        event.delivery_lease_until = timezone.now() + timedelta(seconds=45)
        event.save(
            update_fields=["status", "delivery_lease_id", "delivery_lease_until"]
        )

        with (
            patch.object(deliver_event, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            deliver_event.run(str(event.id))

        stream.assert_not_called()
        countdown = retry.call_args.kwargs["countdown"]
        self.assertGreaterEqual(countdown, 1)
        self.assertLessEqual(countdown, 45)
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.DELIVERING)
        self.assertIsNotNone(event.delivery_lease_id)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_expired_delivery_lease_can_be_reclaimed(self, stream, validate_url):
        self.set_stream_response(stream)
        event = self.make_event()
        old_lease_id = uuid.uuid4()
        event.status = Event.Status.DELIVERING
        event.delivery_lease_id = old_lease_id
        event.delivery_lease_until = timezone.now() - timedelta(seconds=1)
        event.save(
            update_fields=["status", "delivery_lease_id", "delivery_lease_until"]
        )

        deliver_event.run(str(event.id))

        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.DELIVERED)
        self.assertEqual(event.attempt_count, 1)
        self.assertIsNone(event.delivery_lease_id)
        self.assertIsNone(event.delivery_lease_until)
        stream.assert_called_once()

    @patch("apps.webhooks.tasks.httpx.stream")
    def test_pending_event_waits_until_next_attempt(self, stream):
        event = self.make_event()
        event.next_attempt_at = timezone.now() + timedelta(seconds=40)
        event.save(update_fields=["next_attempt_at"])

        with (
            patch.object(deliver_event, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            deliver_event.run(str(event.id))

        stream.assert_not_called()
        countdown = retry.call_args.kwargs["countdown"]
        self.assertGreaterEqual(countdown, 1)
        self.assertLessEqual(countdown, 40)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_successful_delivery_is_recorded(self, stream, validate_url):
        self.set_stream_response(stream)
        event = self.make_event()

        deliver_event.run(str(event.id))

        event.refresh_from_db()
        usage = UsageMonthly.objects.get(project=self.project)
        self.assertEqual(event.status, Event.Status.DELIVERED)
        self.assertEqual(event.attempt_count, 1)
        self.assertIsNotNone(event.delivered_at)
        self.assertIsNone(event.delivery_lease_id)
        self.assertIsNone(event.delivery_lease_until)
        self.assertEqual(event.attempts.count(), 1)
        self.assertEqual(event.attempts.get().status_code, 200)
        self.assertEqual(event.attempts.get().response_body, "ok")
        self.assertEqual(usage.delivery_attempts, 1)
        self.assertEqual(usage.events_delivered, 1)
        self.assertEqual(usage.events_failed, 0)
        validate_url.assert_called_once_with(
            event.endpoint.url, resolve_dns=not bool(settings.WEBHOOK_EGRESS_PROXY)
        )

        args, kwargs = stream.call_args
        self.assertEqual(args[0], "POST")
        self.assertEqual(kwargs["headers"]["X-Webhook-Event"], "payment.completed")
        self.assertEqual(kwargs["headers"]["X-Webhook-Destination"], str(event.endpoint_id))
        self.assertTrue(kwargs["headers"]["X-Webhook-Signature"].startswith("v1="))

    @override_settings(WEBHOOK_MAX_RESPONSE_BODY_BYTES=4)
    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_response_body_capture_is_bounded(self, stream, validate_url):
        self.set_stream_response(stream, body=b"abcdefgh")
        event = self.make_event()

        deliver_event.run(str(event.id))

        self.assertEqual(
            event.attempts.get().response_body,
            "[Non-JSON response omitted for credential safety]",
        )

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_non_retryable_400_fails_immediately(self, stream, validate_url):
        self.set_stream_response(stream, status_code=400, body=b"bad request")
        event = self.make_event()

        deliver_event.run(str(event.id))

        event.refresh_from_db()
        usage = UsageMonthly.objects.get(project=self.project)
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertEqual(event.attempt_count, 1)
        self.assertIsNone(event.next_attempt_at)
        self.assertIsNone(event.delivery_lease_id)
        self.assertIsNone(event.delivery_lease_until)
        self.assertEqual(event.attempts.get().status_code, 400)
        self.assertEqual(usage.delivery_attempts, 1)
        self.assertEqual(usage.events_delivered, 0)
        self.assertEqual(usage.events_failed, 1)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_retryable_500_schedules_backoff(self, stream, validate_url):
        self.set_stream_response(stream, status_code=500, body=b"server error")
        event = self.make_event()

        with (
            patch.object(deliver_event, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            deliver_event.run(str(event.id))

        event.refresh_from_db()
        usage = UsageMonthly.objects.get(project=self.project)
        self.assertEqual(event.status, Event.Status.PENDING)
        self.assertEqual(event.attempt_count, 1)
        self.assertIsNotNone(event.next_attempt_at)
        self.assertIsNone(event.delivery_lease_id)
        self.assertIsNone(event.delivery_lease_until)
        self.assertEqual(usage.delivery_attempts, 1)
        self.assertEqual(usage.events_failed, 0)
        retry.assert_called_once_with(countdown=30)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_retry_after_header_overrides_backoff(self, stream, validate_url):
        self.set_stream_response(
            stream,
            status_code=429,
            body=b"slow down",
            headers={"Retry-After": "75"},
        )
        event = self.make_event()

        with (
            patch.object(deliver_event, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            deliver_event.run(str(event.id))

        retry.assert_called_once_with(countdown=75)

    @patch("apps.webhooks.tasks.deliver_event.delay")
    def test_reconciler_enqueues_due_and_stale_events_only(self, delay):
        now = timezone.now()
        due = self.make_event()

        future = self.make_event()
        future.next_attempt_at = now + timedelta(minutes=5)
        future.save(update_fields=["next_attempt_at"])

        stale = self.make_event()
        stale.status = Event.Status.DELIVERING
        stale.delivery_lease_id = uuid.uuid4()
        stale.delivery_lease_until = now - timedelta(seconds=1)
        stale.save(
            update_fields=["status", "delivery_lease_id", "delivery_lease_until"]
        )

        active = self.make_event()
        active.status = Event.Status.DELIVERING
        active.delivery_lease_id = uuid.uuid4()
        active.delivery_lease_until = now + timedelta(minutes=5)
        active.save(
            update_fields=["status", "delivery_lease_id", "delivery_lease_until"]
        )

        recovered = reconcile_delivery_queue.run()

        self.assertEqual(recovered, 2)
        delay.assert_has_calls(
            [call(str(due.id)), call(str(stale.id))],
            any_order=True,
        )
        self.assertEqual(delay.call_count, 2)
