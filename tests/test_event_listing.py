from rest_framework.test import APITestCase

from apps.webhooks.models import (
    Account,
    APIKey,
    DeliveryAttempt,
    Endpoint,
    Event,
    Project,
)


class EventListingTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(
            account=account,
            name="Production",
            slug="production",
        )
        _, raw_key = APIKey.issue(project=self.project, name="Test key")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {raw_key}"}
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Example",
            url="https://example.com/webhooks",
        )

    def test_list_omits_large_payload_and_attempt_details(self):
        event = Event.objects.create(
            endpoint=self.endpoint,
            event_type="payment.completed",
            payload={"large": "x" * 1000},
            status=Event.Status.DELIVERED,
        )
        DeliveryAttempt.objects.create(
            event=event,
            attempt_number=1,
            status_code=200,
            response_body="ok",
        )

        listed = self.client.get("/api/v1/events/", **self.auth)
        detailed = self.client.get(f"/api/v1/events/{event.id}/", **self.auth)

        self.assertEqual(listed.status_code, 200)
        item = listed.data["results"][0]
        self.assertNotIn("payload", item)
        self.assertNotIn("attempts", item)

        self.assertEqual(detailed.status_code, 200)
        self.assertEqual(detailed.data["payload"], event.payload)
        self.assertEqual(len(detailed.data["attempts"]), 1)
