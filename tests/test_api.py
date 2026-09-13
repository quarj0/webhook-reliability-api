from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.webhooks.models import Endpoint, Event


@override_settings(WEBHOOK_API_KEY="test-api-key")
class WebhookAPITests(APITestCase):
    def setUp(self):
        self.endpoint = Endpoint.objects.create(
            name="Example",
            url="https://example.com/webhooks",
        )
        self.auth = {"HTTP_AUTHORIZATION": "Bearer test-api-key"}

    def test_event_ingest_requires_api_key(self):
        response = self.client.post(
            "/api/v1/events/",
            {
                "endpoint": str(self.endpoint.id),
                "event_type": "payment.completed",
                "payload": {"payment_id": "pay_123"},
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Event.objects.count(), 0)

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_idempotency_key_returns_original_event(self, delay):
        body = {
            "endpoint": str(self.endpoint.id),
            "event_type": "payment.completed",
            "payload": {"payment_id": "pay_123"},
        }
        headers = {
            **self.auth,
            "HTTP_IDEMPOTENCY_KEY": "checkout-123",
        }

        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.post("/api/v1/events/", body, format="json", **headers)
        second = self.client.post("/api/v1/events/", body, format="json", **headers)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(Event.objects.count(), 1)
        delay.assert_called_once_with(first.data["id"])

    def test_endpoint_api_rejects_private_destination(self):
        response = self.client.post(
            "/api/v1/endpoints/",
            {"name": "Internal", "url": "http://127.0.0.1:9000/webhook"},
            format="json",
            **self.auth,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("url", response.data)
