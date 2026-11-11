from unittest.mock import Mock, patch

import httpx
from celery.exceptions import Retry
from django.test import TestCase

from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.tasks import _response_preview, deliver_event


class StreamingFailureTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Streaming", slug="streaming")
        project = Project.objects.create(
            account=account, name="Production", slug="production"
        )
        endpoint = Endpoint.objects.create(
            project=project,
            name="Slow receiver",
            url="https://example.com/webhooks",
        )
        self.event = Event.objects.create(
            endpoint=endpoint, event_type="webhook.test", payload={"ok": True}
        )

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_status_200_with_body_read_failure_must_retry(self, stream, validate):
        response = Mock(status_code=200, headers={})
        response.iter_bytes.side_effect = httpx.ReadTimeout("read timed out")
        stream.return_value.__enter__.return_value = response

        with (
            patch.object(deliver_event, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            deliver_event.run(str(self.event.pk))

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PENDING)
        self.assertEqual(self.event.attempt_count, 1)
        self.assertIsNotNone(self.event.next_attempt_at)
        self.assertIn("read timed out", self.event.last_error)
        self.assertEqual(self.event.attempts.get().status_code, 200)
        self.assertEqual(retry.call_args.kwargs["countdown"], 30)
        self.assertFalse(stream.call_args.kwargs["trust_env"])

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_escaped_lone_surrogate_does_not_resend_successful_delivery(
        self,
        stream,
        validate,
    ):
        from apps.webhooks.models import DeliveryAttempt

        response = Mock(status_code=200, headers={"Content-Type": "application/json"})
        response.iter_bytes.return_value = [b'{"message":"\\ud800"}']
        stream.return_value.__enter__.return_value = response

        deliver_event.run(str(self.event.pk))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DELIVERED)
        self.assertEqual(self.event.attempt_count, 1)
        self.assertIsNone(self.event.delivery_lease_id)
        attempt = DeliveryAttempt.objects.get(event=self.event)
        attempt.response_body.encode("utf-8")  # Must be PostgreSQL-safe.
        self.assertIn(r"\ud800", attempt.response_body)
        self.assertEqual(stream.call_count, 1)

    def test_dripped_response_exceeding_total_budget_raises_timeout(self):
        response = Mock()
        response.iter_bytes.return_value = [b"one-byte"]

        with (
            patch("apps.webhooks.tasks.time.monotonic", return_value=111.0),
            self.assertRaisesRegex(httpx.ReadTimeout, "delivery time budget"),
        ):
            _response_preview(response, deadline=110.0)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_permanent_status_survives_response_body_failure(self, stream, validate):
        response = Mock(status_code=400, headers={})
        response.iter_bytes.side_effect = httpx.ReadTimeout("broken response")
        stream.return_value.__enter__.return_value = response

        with patch.object(deliver_event, "retry") as retry:
            deliver_event.run(str(self.event.pk))

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.FAILED)
        self.assertEqual(self.event.attempt_count, 1)
        self.assertEqual(self.event.attempts.get().status_code, 400)
        retry.assert_not_called()

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_retry_after_survives_response_body_failure(self, stream, validate):
        response = Mock(status_code=429, headers={"Retry-After": "900"})
        response.iter_bytes.side_effect = httpx.RemoteProtocolError("broken response")
        stream.return_value.__enter__.return_value = response

        with (
            patch.object(deliver_event, "retry", side_effect=Retry()) as retry,
            self.assertRaises(Retry),
        ):
            deliver_event.run(str(self.event.pk))

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PENDING)
        self.assertEqual(self.event.attempts.get().status_code, 429)
        retry.assert_called_once_with(countdown=900)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_legacy_invalid_event_type_fails_without_network(self, stream, validate):
        self.event.event_type = "charge\r\nX-Injected: yes"
        self.event.save(update_fields=["event_type"])
        response = Mock(status_code=200, headers={})
        response.iter_bytes.return_value = [b"ok"]
        stream.return_value.__enter__.return_value = response

        deliver_event.run(str(self.event.pk))

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.FAILED)
        self.assertIsNone(self.event.delivery_lease_id)
        self.assertFalse(self.event.attempts.exists())
        stream.assert_not_called()
