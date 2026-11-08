"""Outbound fan-out API: atomic quota, idempotency and tenant boundaries."""

from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly


class OutboundFanoutTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Example", slug="fanout-example")
        self.project = Project.objects.create(
            account=account, name="Staging", slug="staging",
            monthly_event_quota=100,
        )
        _, key = APIKey.issue(project=self.project, name="Fanout test")
        self.auth = {
            "HTTP_AUTHORIZATION": "Bearer " + key,
            "HTTP_IDEMPOTENCY_KEY": "fanout-order-123",
        }
        self.first = Endpoint.objects.create(
            project=self.project, name="First",
            url="https://receiver-one.example.net/webhook",
        )
        self.second = Endpoint.objects.create(
            project=self.project, name="Second",
            url="https://receiver-two.example.net/webhook",
        )
        self.third = Endpoint.objects.create(
            project=self.project, name="Third",
            url="https://receiver-three.example.net/webhook",
        )
        other_account = Account.objects.create(
            name="Foreign", slug="fanout-foreign"
        )
        foreign_project = Project.objects.create(
            account=other_account, name="Private", slug="private"
        )
        self.foreign = Endpoint.objects.create(
            project=foreign_project, name="Foreign",
            url="https://foreign.example.net/webhook",
        )

    def body(self, endpoints=None, payload=None):
        return {
            "endpoints": [
                str(self.first.id), str(self.second.id)
            ] if endpoints is None else endpoints,
            "event_type": "booking.confirmed",
            "payload": {"reference": "BK-123"} if payload is None else payload,
        }

    def post(self, body=None, **headers):
        return self.client.post(
            "/api/v1/events/fanout/",
            self.body() if body is None else body,
            format="json",
            **{**self.auth, **headers},
        )

    @patch("apps.webhooks.fanout.deliver_event.delay")
    def test_one_event_and_independent_delivery_task_per_destination(self, send):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertFalse(response.data["duplicate"])
        self.assertEqual(response.data["routed"], 2)
        self.assertEqual(len(response.data["events"]), 2)
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(
            set(Event.objects.values_list("endpoint_id", flat=True)),
            {self.first.id, self.second.id},
        )
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested, 2
        )
        called = {args[0] for args, _ in (call for call in send.call_args_list)}
        self.assertEqual(
            called, {str(event.pk) for event in Event.objects.all()}
        )

    @patch("apps.webhooks.fanout.deliver_event.delay")
    def test_idempotent_retry_never_charges_or_enqueues_again(self, send):
        with self.captureOnCommitCallbacks(execute=True):
            first = self.post()
        repeated = self.post(self.body([
            str(self.second.id), str(self.first.id)
        ]))
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(repeated.status_code, 200, repeated.data)
        self.assertTrue(repeated.data["duplicate"])
        self.assertEqual(
            {row["id"] for row in first.data["events"]},
            {row["id"] for row in repeated.data["events"]},
        )
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested, 2
        )
        self.assertEqual(send.call_count, 2)

    def test_conflicting_payload_and_recipients_fail_closed(self):
        self.assertEqual(self.post().status_code, 201)
        old_count = Event.objects.count()
        changed = self.post(self.body(
            payload={"reference": "OTHER"}
        ))
        different_destinations = self.post(self.body([
            str(self.first.id), str(self.third.id)
        ]))
        different_type = self.post({
            **self.body(), "event_type": "booking.cancelled"
        })
        for response in (changed, different_destinations, different_type):
            self.assertEqual(response.status_code, 409, response.data)
            self.assertEqual(response.data["code"], "IDEMPOTENCY_KEY_CONFLICT")
        self.assertEqual(Event.objects.count(), old_count)
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested, 2
        )

    def test_invalid_recipient_never_creates_partial_events(self):
        invalid = self.post(self.body([
            str(self.first.id), str(self.foreign.id)
        ]))
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(Event.objects.count(), 0)
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project
        ).exists())

        self.second.is_active = False
        self.second.save(update_fields=["is_active"])
        inactive = self.post()
        self.assertEqual(inactive.status_code, 400)
        self.assertEqual(Event.objects.count(), 0)

    def test_duplicate_endpoints_rejected(self):
        result = self.post(self.body([
            str(self.first.id), str(self.first.id)
        ]))
        self.assertEqual(result.status_code, 400)
        self.assertFalse(Event.objects.exists())

    def test_api_key_and_idempotency_required(self):
        missing_auth = self.client.post(
            "/api/v1/events/fanout/", self.body(), format="json"
        )
        self.assertEqual(missing_auth.status_code, 401)
        missing_key = self.post(HTTP_IDEMPOTENCY_KEY="")
        self.assertEqual(missing_key.status_code, 400)
        huge_key = self.post(HTTP_IDEMPOTENCY_KEY="z" * 256)
        self.assertEqual(huge_key.status_code, 400)
        self.assertFalse(Event.objects.exists())

    @override_settings(WEBHOOK_MAX_FANOUT=2)
    def test_fanout_limit_is_enforced_before_writes(self):
        response = self.post(self.body([
            str(self.first.id), str(self.second.id), str(self.third.id)
        ]))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Event.objects.exists())

    def test_quota_failure_rolls_back_all_events_and_usage(self):
        self.project.monthly_event_quota = 1
        self.project.save(update_fields=["monthly_event_quota"])
        blocked = self.post()
        self.assertEqual(blocked.status_code, 429, blocked.data)
        self.assertFalse(Event.objects.exists())
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project
        ).exists())

    def test_existing_delivery_semantics_are_unchanged(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        for event in Event.objects.filter(endpoint__project=self.project):
            self.assertEqual(event.status, Event.Status.PENDING)
            self.assertTrue(event.idempotency_key.startswith("fanout:"))
            self.assertEqual(event.attempt_count, 0)
            self.assertEqual(event.payload, {"reference": "BK-123"})
