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
        called = {call.args[0] for call in send.call_args_list}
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

    def separate_deliveries(self, second_payload=None):
        return {
            "deliveries": [
                {
                    "endpoint": str(self.first.id),
                    "event_type": "booking.confirmed",
                    "payload": {"booking_id": "BK-1042"},
                },
                {
                    "endpoint": str(self.second.id),
                    "event_type": "device.alert",
                    "payload": second_payload or {"device_id": "AL-100"},
                },
            ]
        }

    @patch("apps.webhooks.fanout.deliver_event.delay")
    def test_distinct_events_can_share_one_receiver_url(self, send):
        self.second.url = self.first.url
        self.second.save(update_fields=["url"])
        body = self.separate_deliveries()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(body)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(response.data["routed"], 2)
        one = Event.objects.get(endpoint=self.first)
        two = Event.objects.get(endpoint=self.second)
        self.assertEqual(one.endpoint.url, two.endpoint.url)
        self.assertNotEqual(one.id, two.id)
        self.assertEqual(one.event_type, "booking.confirmed")
        self.assertEqual(one.payload, {"booking_id": "BK-1042"})
        self.assertEqual(two.event_type, "device.alert")
        self.assertEqual(two.payload, {"device_id": "AL-100"})
        self.assertEqual(
            {item["event_type"] for item in response.data["events"]},
            {"booking.confirmed", "device.alert"},
        )
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested, 2
        )

    @patch("apps.webhooks.fanout.deliver_event.delay")
    def test_per_recipient_idempotency_is_order_independent(self, send):
        body = self.separate_deliveries()
        with self.captureOnCommitCallbacks(execute=True):
            initial = self.post(body)
        reordered = self.post({"deliveries": list(reversed(body["deliveries"]))})
        self.assertEqual(initial.status_code, 201, initial.data)
        self.assertEqual(reordered.status_code, 200, reordered.data)
        self.assertTrue(reordered.data["duplicate"])
        self.assertEqual(
            {row["id"] for row in initial.data["events"]},
            {row["id"] for row in reordered.data["events"]},
        )
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested, 2
        )

    def test_per_recipient_change_reusing_key_returns_conflict(self):
        body = self.separate_deliveries()
        self.assertEqual(self.post(body).status_code, 201)
        changed_type = self.separate_deliveries()
        changed_type["deliveries"][1]["event_type"] = "device.recovered"
        changed_payload = self.separate_deliveries({"device_id": "AL-101"})
        for changed in (changed_type, changed_payload):
            response = self.post(changed)
            self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(Event.objects.count(), 2)

    def test_per_recipient_rejects_mixed_or_duplicate_input(self):
        body = self.separate_deliveries()
        mixed = {**body, "event_type": "booking.confirmed"}
        duplicate = self.separate_deliveries()
        duplicate["deliveries"][1]["endpoint"] = str(self.first.id)
        for invalid in (mixed, duplicate, {"deliveries": []}):
            response = self.post(invalid)
            self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Event.objects.exists())

    def test_per_recipient_rejects_foreign_destination_atomically(self):
        body = self.separate_deliveries()
        body["deliveries"][1]["endpoint"] = str(self.foreign.id)
        response = self.post(body)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Event.objects.exists())
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project
        ).exists())

    def test_per_recipient_quota_failure_rolls_back_all(self):
        self.project.monthly_event_quota = 1
        self.project.save(update_fields=["monthly_event_quota"])
        response = self.post(self.separate_deliveries())
        self.assertEqual(response.status_code, 429, response.data)
        self.assertFalse(Event.objects.exists())
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project
        ).exists())

    @override_settings(WEBHOOK_MAX_FANOUT=2)
    def test_per_recipient_fanout_limit(self):
        body = self.separate_deliveries()
        body["deliveries"].append({
            "endpoint": str(self.third.id),
            "event_type": "task.updated",
            "payload": {"task_id": "T-104"},
        })
        response = self.post(body)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Event.objects.exists())
