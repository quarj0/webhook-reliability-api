from unittest.mock import Mock, patch

from django.test import TestCase

from apps.webhooks.models import Endpoint, Event
from apps.webhooks.tasks import _backoff_seconds, _signature, deliver_event


class DeliveryTaskTests(TestCase):
    def test_backoff_schedule_is_bounded(self):
        self.assertEqual(_backoff_seconds(1), 30)
        self.assertEqual(_backoff_seconds(2), 120)
        self.assertEqual(_backoff_seconds(3), 600)
        self.assertEqual(_backoff_seconds(99), 21600)

    def test_signature_is_deterministic(self):
        body = b'{"hello":"world"}'
        first = _signature("secret", "123", body)
        second = _signature("secret", "123", body)

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("v1="))

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.post")
    def test_successful_delivery_is_recorded(self, post, validate_url):
        post.return_value = Mock(status_code=200, text="ok")
        endpoint = Endpoint.objects.create(
            name="Example",
            url="https://example.com/webhooks",
        )
        event = Event.objects.create(
            endpoint=endpoint,
            event_type="payment.completed",
            payload={"payment_id": "pay_123"},
        )

        deliver_event.run(str(event.id))

        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.DELIVERED)
        self.assertEqual(event.attempt_count, 1)
        self.assertIsNotNone(event.delivered_at)
        self.assertEqual(event.attempts.count(), 1)
        self.assertEqual(event.attempts.get().status_code, 200)
        validate_url.assert_called_once_with(endpoint.url)

        _, kwargs = post.call_args
        self.assertEqual(kwargs["headers"]["X-Webhook-Event"], "payment.completed")
        self.assertTrue(kwargs["headers"]["X-Webhook-Signature"].startswith("v1="))
