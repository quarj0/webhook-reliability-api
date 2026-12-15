from unittest.mock import patch

from rest_framework.test import APITestCase

from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.usage import current_period_start


class WebhookAPITests(APITestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(
            account=self.account,
            name="Production",
            slug="production",
        )
        self.api_key, self.raw_key = APIKey.issue(
            project=self.project,
            name="Test key",
        )
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.raw_key}"}
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Example",
            url="https://example.com/webhooks",
        )

        self.other_account = Account.objects.create(name="Other", slug="other")
        self.other_project = Project.objects.create(
            account=self.other_account,
            name="Production",
            slug="production",
        )
        self.other_endpoint = Endpoint.objects.create(
            project=self.other_project,
            name="Private",
            url="https://example.org/webhooks",
        )


    def test_invalid_api_key_is_rejected(self):
        response = self.client.get(
            "/api/v1/project/",
            HTTP_AUTHORIZATION="Bearer whrk_deadbeefdeadbeef_invalid",
        )

        self.assertEqual(response.status_code, 401)

    def test_revoked_api_key_is_rejected(self):
        self.api_key.revoke()

        response = self.client.get("/api/v1/project/", **self.auth)

        self.assertEqual(response.status_code, 401)

    def test_project_endpoint_isolation(self):
        response = self.client.get("/api/v1/endpoints/", **self.auth)

        self.assertEqual(response.status_code, 200)
        ids = {item["id"] for item in response.data["results"]}
        self.assertIn(str(self.endpoint.id), ids)
        self.assertNotIn(str(self.other_endpoint.id), ids)






    def test_usage_endpoint_returns_current_period(self):
        self.project.monthly_event_quota = 100
        self.project.save(update_fields=["monthly_event_quota"])
        UsageMonthly.objects.create(
            project=self.project,
            period_start=current_period_start(),
            events_ingested=25,
            delivery_attempts=30,
            events_delivered=20,
            events_failed=2,
        )

        response = self.client.get("/api/v1/usage/", **self.auth)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["events_ingested"], 25)
        self.assertEqual(response.data["event_quota"], 100)
        self.assertEqual(response.data["events_remaining"], 75)




    def test_endpoint_api_rejects_private_destination(self):
        response = self.client.post(
            "/api/v1/endpoints/",
            {"name": "Internal", "url": "http://127.0.0.1:9000/webhook"},
            format="json",
            **self.auth,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("url", response.data)

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_signing_secret_is_only_returned_when_endpoint_is_created(
        self, validate_url
    ):
        created = self.client.post(
            "/api/v1/endpoints/",
            {"name": "Receiver", "url": "https://receiver.example/webhook"},
            format="json",
            **self.auth,
        )
        listed = self.client.get("/api/v1/endpoints/", **self.auth)

        self.assertEqual(created.status_code, 201)
        self.assertIn("signing_secret", created.data)
        self.assertNotIn("signing_secret", listed.data["results"][0])
        validate_url.assert_called_once()

    def test_rotate_endpoint_signing_secret(self):
        old_secret = self.endpoint.signing_secret

        response = self.client.post(
            f"/api/v1/endpoints/{self.endpoint.id}/rotate-secret/",
            format="json",
            **self.auth,
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.data["signing_secret"], old_secret)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.signing_secret, response.data["signing_secret"])



    def test_stats_are_scoped_to_project(self):
        Event.objects.create(
            endpoint=self.endpoint,
            event_type="a",
            payload={},
            status=Event.Status.DELIVERED,
        )
        Event.objects.create(
            endpoint=self.other_endpoint,
            event_type="b",
            payload={},
            status=Event.Status.FAILED,
        )

        from datetime import timedelta

        from django.contrib.auth import get_user_model
        from django.utils import timezone

        from apps.controlplane.models import AccountMembership, ControlToken

        user = get_user_model().objects.create_user(username="metrics-reader")
        AccountMembership.objects.create(account=self.project.account, user=user, role="developer")
        _, token = ControlToken.issue(
            user=user, name="Metrics", expires_at=timezone.now() + timedelta(hours=1),
        )
        response = self.client.get(
            f"/control/v2/projects/{self.project.pk}/delivery-stats/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["events"]["total"], 1)
        self.assertEqual(response.data["events"]["delivered"], 1)
        self.assertEqual(response.data["events"]["failed"], 0)

    def test_raw_api_key_is_not_stored(self):
        self.assertNotEqual(self.api_key.key_hash, self.raw_key)
        self.assertTrue(self.api_key.matches(self.raw_key))
