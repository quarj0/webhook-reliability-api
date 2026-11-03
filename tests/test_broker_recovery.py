from unittest.mock import patch

from rest_framework.test import APITestCase

from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project


class BrokerRecoveryTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        project = Project.objects.create(
            account=account,
            name="Production",
            slug="production",
        )
        _, raw_key = APIKey.issue(project=project, name="Test key")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {raw_key}"}
        self.endpoint = Endpoint.objects.create(
            project=project,
            name="Example",
            url="https://example.com/webhooks",
        )

    @patch(
        "apps.webhooks.views.deliver_event.delay",
        side_effect=RuntimeError("broker down"),
    )
    def test_event_remains_accepted_when_initial_publish_fails(self, delay):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                "/api/v1/events/",
                {
                    "endpoint": str(self.endpoint.id),
                    "event_type": "payment.completed",
                    "payload": {"payment_id": "pay_123"},
                },
                format="json",
                **self.auth,
            )

        self.assertEqual(response.status_code, 201)
        event = Event.objects.get(id=response.data["id"])
        self.assertEqual(event.status, Event.Status.PENDING)
        self.assertIsNone(event.next_attempt_at)
        delay.assert_called_once_with(str(event.id))
