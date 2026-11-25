"""Cross-application HTTP contract tests for public recommendation readiness.

These are real Django API + Celery delivery-code integration checks against
simulated HTTP receivers. They do not claim live Slack, MQTT, SMS or email
provider compatibility.
"""

import hashlib
import hmac
import json
from unittest.mock import Mock, patch

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import deliver_event

SCENARIOS = (
    (
        "collaboration",
        "task.updated",
        {"task_id": "T-104", "status": "done", "assignee": "person-23"},
    ),
    (
        "iot_gateway",
        "sensor.temperature.high",
        {"device_id": "S-7", "temperature_c": 42.8, "unit": "C"},
    ),
    (
        "notifications",
        "notification.requested",
        {"recipient_id": "U-21", "channel": "push", "template": "mention"},
    ),
    (
        "ai_automation",
        "document.processed",
        {"job_id": "JOB-39", "result": "ready"},
    ),
    (
        "logistics",
        "vehicle.arrived",
        {"shipment_id": "SHIP-9", "checkpoint": "Accra hub"},
    ),
    (
        "identity_workflow",
        "verification.completed",
        {"session_id": "VER-4", "decision": "review_required"},
    ),
)


@override_settings(WEBHOOK_EGRESS_PROXY="http://egress-proxy:3128")
class OutgoingApplicationCompatibilityTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(
            name="Integration review", slug="integration-review"
        )
        self.project = Project.objects.create(
            account=account, name="Staging", slug="staging", monthly_event_quota=100
        )
        _, raw_key = APIKey.issue(project=self.project, name="Trusted backend")
        self.auth = {"HTTP_AUTHORIZATION": "Bearer " + raw_key}

    @patch("apps.webhooks.views.deliver_event.delay")
    @patch("apps.webhooks.tasks.stream_delivery")
    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    def test_six_unrelated_applications_use_the_same_signed_delivery_contract(
        self, validate_url, stream, dispatch
    ):
        response = Mock(status_code=202, headers={})
        response.iter_bytes.return_value = [b"stored"]
        stream.return_value.__enter__.return_value = response

        for name, event_type, payload in SCENARIOS:
            with self.subTest(application=name):
                endpoint = Endpoint.objects.create(
                    project=self.project,
                    name=name,
                    url=f"https://{name}.example.com/hooks/hookstride/",
                )
                input_data = {
                    "endpoint": str(endpoint.id),
                    "event_type": event_type,
                    "payload": payload,
                }
                headers = {
                    **self.auth,
                    "HTTP_IDEMPOTENCY_KEY": f"compat-{name}-event-1",
                }
                with self.captureOnCommitCallbacks(execute=True):
                    accepted = self.client.post(
                        "/api/v1/events/", input_data, format="json", **headers
                    )
                self.assertEqual(accepted.status_code, 201, accepted.data)
                self.assertEqual(
                    Event.objects.get(id=accepted.data["id"]).status, "pending"
                )
                dispatch.assert_any_call(accepted.data["id"])

                deliver_event.run(accepted.data["id"])
                event = Event.objects.get(id=accepted.data["id"])
                self.assertEqual(event.status, Event.Status.DELIVERED)
                self.assertEqual(event.attempt_count, 1)
                self.assertEqual(event.attempts.count(), 1)

                args, kwargs = stream.call_args
                self.assertEqual(args, ("POST", endpoint.url))
                self.assertEqual(kwargs["proxy"], "http://egress-proxy:3128")
                self.assertFalse(kwargs["follow_redirects"])
                self.assertFalse(kwargs["trust_env"])
                self.assertEqual(kwargs["headers"]["User-Agent"], "Hookstride/0.3")
                self.assertEqual(kwargs["headers"]["X-Webhook-Event"], event_type)
                self.assertEqual(kwargs["headers"]["X-Webhook-Id"], str(event.id))
                envelope = json.loads(kwargs["content"])
                self.assertEqual(envelope["id"], str(event.id))
                self.assertEqual(envelope["type"], event_type)
                self.assertEqual(envelope["data"], payload)
                stamp = kwargs["headers"]["X-Webhook-Timestamp"]
                expected = (
                    "v1="
                    + hmac.new(
                        endpoint.signing_secret.encode(),
                        stamp.encode() + b"." + kwargs["content"],
                        hashlib.sha256,
                    ).hexdigest()
                )
                self.assertTrue(
                    hmac.compare_digest(
                        expected, kwargs["headers"]["X-Webhook-Signature"]
                    )
                )
                validate_url.assert_any_call(endpoint.url, resolve_dns=False)

                duplicate = self.client.post(
                    "/api/v1/events/", input_data, format="json", **headers
                )
                self.assertEqual(duplicate.status_code, 200, duplicate.data)
                self.assertEqual(duplicate.data["id"], accepted.data["id"])

        self.assertEqual(Event.objects.count(), len(SCENARIOS))
        self.assertEqual(dispatch.call_count, len(SCENARIOS))
        self.assertEqual(stream.call_count, len(SCENARIOS))
        self.assertEqual(
            UsageMonthly.objects.get(project=self.project).events_ingested,
            len(SCENARIOS),
        )

    def test_cross_project_receiver_cannot_be_targeted(self):
        other = Project.objects.create(
            account=Account.objects.create(name="Isolated", slug="isolated"),
            name="Tenant two",
            slug="tenant-two",
        )
        alien_endpoint = Endpoint.objects.create(
            project=other, name="Other app", url="https://other.example.com/webhook"
        )
        reply = self.client.post(
            "/api/v1/events/",
            {
                "endpoint": str(alien_endpoint.id),
                "event_type": "task.updated",
                "payload": {"task_id": "NOT-MINE"},
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(reply.status_code, 400)
        self.assertFalse(Event.objects.exists())

    def test_client_cannot_send_without_project_api_key(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="IoT", url="https://iot.example.com/receive"
        )
        reply = self.client.post(
            "/api/v1/events/",
            {
                "endpoint": str(endpoint.id),
                "event_type": "sensor.temperature.high",
                "payload": {"device_id": "S-7"},
            },
            format="json",
        )
        self.assertEqual(reply.status_code, 401)
        self.assertFalse(Event.objects.exists())
