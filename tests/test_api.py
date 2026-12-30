import uuid
from unittest.mock import patch

from django.test import override_settings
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

        self.assertEqual(response.status_code, 401)
        self.assertEqual(Event.objects.count(), 0)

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

    def test_go_pilot_rejects_new_django_deliveries_without_charging_quota(self):
        second_endpoint = Endpoint.objects.create(
            project=self.project, name="Second", url="https://example.com/second"
        )
        legacy = Event.objects.create(
            endpoint=self.endpoint, event_type="task.updated", payload={},
            status=Event.Status.DELIVERED, idempotency_key="existing-django-event",
        )
        payload = {"event_type": "task.updated", "payload": {}}
        with (
            override_settings(GO_DELIVERY_PROJECT_ID=str(self.project.pk).upper()),
            self.captureOnCommitCallbacks(execute=False) as callbacks,
        ):
            single = self.client.post(
                "/api/v1/events/", {**payload, "endpoint": str(self.endpoint.pk)},
                format="json", HTTP_IDEMPOTENCY_KEY="go-pilot-new", **self.auth,
            )
            fanout = self.client.post(
                "/api/v1/events/fanout/",
                {**payload, "endpoints": [str(self.endpoint.pk), str(second_endpoint.pk)]},
                format="json", HTTP_IDEMPOTENCY_KEY="go-pilot-batch", **self.auth,
            )
            replay = self.client.post(f"/api/v1/events/{legacy.pk}/replay/", **self.auth)
            duplicate = self.client.post(
                "/api/v1/events/", {**payload, "endpoint": str(self.endpoint.pk)},
                format="json", HTTP_IDEMPOTENCY_KEY="existing-django-event", **self.auth,
            )
        for result in (single, fanout, replay):
            self.assertEqual(result.status_code, 409)
            self.assertEqual(result.data["code"], "GO_DELIVERY_REQUIRED")
            self.assertEqual(
                result.data["detail"], "Submit events through this project's event API.",
            )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.data["id"], str(legacy.pk))
        self.assertEqual(list(Event.objects.values_list("id", flat=True)), [legacy.pk])
        self.assertFalse(UsageMonthly.objects.filter(project=self.project).exists())
        self.assertEqual(callbacks, [])

    def test_go_pilot_guard_applies_only_to_configured_projects(self):
        with override_settings(GO_DASHBOARD_PROJECT_ID=str(self.other_project.pk)):
            response = self.client.post(
                "/api/v1/events/",
                {"endpoint": str(self.endpoint.pk), "event_type": "task.updated", "payload": {}},
                format="json", **self.auth,
            )
        self.assertEqual(response.status_code, 201)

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
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        delay.assert_called_once_with(first.data["id"])

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_idempotency_key_conflict_is_rejected(self, delay):
        headers = {
            **self.auth,
            "HTTP_IDEMPOTENCY_KEY": "checkout-456",
        }
        first_body = {
            "endpoint": str(self.endpoint.id),
            "event_type": "payment.completed",
            "payload": {"payment_id": "pay_123"},
        }
        second_body = {
            **first_body,
            "payload": {"payment_id": "pay_DIFFERENT"},
        }

        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.post(
                "/api/v1/events/",
                first_body,
                format="json",
                **headers,
            )
        second = self.client.post(
            "/api/v1/events/",
            second_body,
            format="json",
            **headers,
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.data["code"], "IDEMPOTENCY_KEY_CONFLICT")
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        delay.assert_called_once()

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_monthly_quota_blocks_new_event_but_not_idempotent_replay(self, delay):
        self.project.monthly_event_quota = 1
        self.project.save(update_fields=["monthly_event_quota"])
        body = {
            "endpoint": str(self.endpoint.id),
            "event_type": "payment.completed",
            "payload": {"payment_id": "pay_123"},
        }

        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.post(
                "/api/v1/events/",
                body,
                format="json",
                HTTP_IDEMPOTENCY_KEY="quota-1",
                **self.auth,
            )

        blocked = self.client.post(
            "/api/v1/events/",
            {**body, "payload": {"payment_id": "pay_456"}},
            format="json",
            HTTP_IDEMPOTENCY_KEY="quota-2",
            **self.auth,
        )
        duplicate = self.client.post(
            "/api/v1/events/",
            body,
            format="json",
            HTTP_IDEMPOTENCY_KEY="quota-1",
            **self.auth,
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(str(blocked.data["code"]), "EVENT_QUOTA_EXCEEDED")
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.data["id"], first.data["id"])
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        delay.assert_called_once()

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

    def test_cannot_send_to_another_projects_endpoint(self):
        response = self.client.post(
            "/api/v1/events/",
            {
                "endpoint": str(self.other_endpoint.id),
                "event_type": "payment.completed",
                "payload": {"payment_id": "pay_123"},
            },
            format="json",
            **self.auth,
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Event.objects.count(), 0)

    def test_missing_or_inactive_destination_error_is_actionable_and_scoped(self):
        for endpoint_id in (str(self.other_endpoint.id), str(uuid.uuid4())):
            response = self.client.post(
                "/api/v1/events/",
                {
                    "endpoint": endpoint_id,
                    "event_type": "booking.confirmed",
                    "payload": {"booking_id": "BK-1042"},
                },
                format="json",
                **self.auth,
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("endpoint", response.data)
            explanation = str(response.data["endpoint"][0])
            self.assertIn("Destination not found or inactive", explanation)
            self.assertIn("same project", explanation)
            self.assertNotIn("Invalid pk", explanation)

        self.endpoint.is_active = False
        self.endpoint.save(update_fields=["is_active"])
        response = self.client.post(
            "/api/v1/events/",
            {
                "endpoint": str(self.endpoint.id),
                "event_type": "booking.confirmed",
                "payload": {},
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Destination not found or inactive", str(response.data))
        self.assertEqual(Event.objects.count(), 0)

    @override_settings(WEBHOOK_MAX_PAYLOAD_BYTES=16)
    def test_event_payload_size_limit(self):
        response = self.client.post(
            "/api/v1/events/",
            {
                "endpoint": str(self.endpoint.id),
                "event_type": "payload.too-large",
                "payload": {"data": "x" * 50},
            },
            format="json",
            **self.auth,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("payload", response.data)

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

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_terminal_event_can_be_replayed(self, delay):
        source = Event.objects.create(
            endpoint=self.endpoint,
            event_type="invoice.paid",
            payload={"invoice": "inv_123"},
            status=Event.Status.DELIVERED,
        )

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/api/v1/events/{source.id}/replay/",
                format="json",
                **self.auth,
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["replayed_from"], source.id)
        replay = Event.objects.get(id=response.data["id"])
        self.assertEqual(replay.replayed_from, source)
        self.assertEqual(replay.payload, source.payload)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        delay.assert_called_once_with(str(replay.id))

    def test_pending_event_cannot_be_replayed(self):
        source = Event.objects.create(
            endpoint=self.endpoint,
            event_type="invoice.paid",
            payload={"invoice": "inv_123"},
        )

        response = self.client.post(
            f"/api/v1/events/{source.id}/replay/",
            format="json",
            **self.auth,
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "EVENT_NOT_REPLAYABLE")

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

        response = self.client.get("/api/v1/stats/", **self.auth)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["events"]["total"], 1)
        self.assertEqual(response.data["events"]["delivered"], 1)
        self.assertEqual(response.data["events"]["failed"], 0)

    def test_raw_api_key_is_not_stored(self):
        self.assertNotEqual(self.api_key.key_hash, self.raw_key)
        self.assertTrue(self.api_key.matches(self.raw_key))
