from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.controlplane.models import (
    ExternalConsumerIdentity,
    ProjectSubscription,
    SubscriptionEvent,
)
from apps.webhooks.models import Endpoint, Event

RAPID_SETTINGS = {
    "RAPIDAPI_ENABLED": True,
    "RAPIDAPI_PROXY_SECRET": "rapidapi-proxy-secret-that-is-long-enough-for-tests",
    "RAPIDAPI_PLAN_EVENT_QUOTAS": {
        "BASIC": 1000,
        "PRO": 10000,
        "ULTRA": 100000,
        "MEGA": 1000000,
        "CUSTOM": None,
    },
}


@override_settings(**RAPID_SETTINGS)
class RapidAPIIngressTests(APITestCase):
    def headers(self, user="rapid-user", subscription="PRO"):
        return {
            "HTTP_X_RAPIDAPI_PROXY_SECRET": RAPID_SETTINGS["RAPIDAPI_PROXY_SECRET"],
            "HTTP_X_RAPIDAPI_USER": user,
            "HTTP_X_RAPIDAPI_SUBSCRIPTION": subscription,
            "HTTP_X_RAPIDAPI_VERSION": "1.0",
            "HTTP_X_RAPIDAPI_HOST": "webhook-reliability.p.rapidapi.com",
        }

    def test_proxy_secret_is_required(self):
        response = self.client.get(
            "/rapidapi/v1/project/",
            HTTP_X_RAPIDAPI_USER="rapid-user",
            HTTP_X_RAPIDAPI_SUBSCRIPTION="PRO",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(ExternalConsumerIdentity.objects.count(), 0)

    def test_first_request_provisions_isolated_project_and_subscription(self):
        response = self.client.get("/rapidapi/v1/project/", **self.headers())

        self.assertEqual(response.status_code, 200)
        identity = ExternalConsumerIdentity.objects.select_related(
            "project__account"
        ).get()
        subscription = ProjectSubscription.objects.get(project=identity.project)
        self.assertEqual(identity.provider, ExternalConsumerIdentity.Provider.RAPIDAPI)
        self.assertEqual(identity.external_id, "rapid-user")
        self.assertEqual(identity.project.monthly_event_quota, 10000)
        self.assertEqual(subscription.provider, ProjectSubscription.Provider.RAPIDAPI)
        self.assertEqual(subscription.plan_code, "PRO")
        self.assertEqual(SubscriptionEvent.objects.count(), 1)
        self.assertEqual(response.data["id"], str(identity.project_id))

    def test_plan_header_updates_internal_quota_and_audit_event(self):
        first = self.client.get(
            "/rapidapi/v1/project/", **self.headers(subscription="PRO")
        )
        second = self.client.get(
            "/rapidapi/v1/project/", **self.headers(subscription="ULTRA")
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        identity = ExternalConsumerIdentity.objects.select_related("project").get()
        identity.project.refresh_from_db()
        subscription = ProjectSubscription.objects.get(project=identity.project)
        self.assertEqual(identity.project.monthly_event_quota, 100000)
        self.assertEqual(subscription.plan_code, "ULTRA")
        self.assertEqual(SubscriptionEvent.objects.count(), 2)
        self.assertEqual(
            SubscriptionEvent.objects.first().event_type,
            "subscription.plan_changed",
        )

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_rapidapi_consumer_can_ingest_event_without_internal_api_key(self, delay):
        provisioned = self.client.get("/rapidapi/v1/project/", **self.headers())
        self.assertEqual(provisioned.status_code, 200)
        identity = ExternalConsumerIdentity.objects.get()
        endpoint = Endpoint.objects.create(
            project=identity.project,
            name="Receiver",
            url="https://example.com/webhooks",
        )

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                "/rapidapi/v1/events/",
                {
                    "endpoint": str(endpoint.id),
                    "event_type": "payment.completed",
                    "payload": {"payment_id": "pay_rapid"},
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="rapid-1",
                **self.headers(),
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Event.objects.count(), 1)
        delay.assert_called_once_with(response.data["id"])
        duplicate = self.client.post(
            "/rapidapi/v1/events/",
            {
                "endpoint": str(endpoint.id),
                "event_type": "payment.completed",
                "payload": {"payment_id": "pay_rapid"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="rapid-1",
            **self.headers(),
        )
        self.assertEqual(duplicate.status_code, 200, duplicate.data)
        self.assertEqual(duplicate.data["id"], response.data["id"])
        self.assertEqual(duplicate.data["payload"], {"payment_id": "pay_rapid"})
        self.assertEqual(Event.objects.count(), 1)
        delay.assert_called_once_with(response.data["id"])

    def test_rapidapi_consumers_are_project_isolated(self):
        first = self.client.get("/rapidapi/v1/project/", **self.headers(user="alice"))
        second = self.client.get("/rapidapi/v1/project/", **self.headers(user="bob"))
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        alice = ExternalConsumerIdentity.objects.get(external_id="alice")
        endpoint = Endpoint.objects.create(
            project=alice.project,
            name="Alice only",
            url="https://example.com/alice",
        )

        response = self.client.post(
            "/rapidapi/v1/events/",
            {
                "endpoint": str(endpoint.id),
                "event_type": "private.event",
                "payload": {"value": 1},
            },
            format="json",
            **self.headers(user="bob"),
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Event.objects.count(), 0)

    def test_unsupported_subscription_is_rejected_without_provisioning(self):
        response = self.client.get(
            "/rapidapi/v1/project/",
            **self.headers(subscription="UNKNOWN"),
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(ExternalConsumerIdentity.objects.count(), 0)

    @override_settings(RAPIDAPI_ENABLED=False)
    def test_disabled_provider_cannot_provision(self):
        response = self.client.get("/rapidapi/v1/project/", **self.headers())
        self.assertEqual(response.status_code, 401)
        self.assertFalse(ExternalConsumerIdentity.objects.exists())

    def test_external_quota_is_not_capped_by_direct_free_allowance(self):
        from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota

        headers = self.headers(subscription="ULTRA")
        self.assertEqual(self.client.get("/rapidapi/v1/project/", **headers).status_code, 200)
        project = ExternalConsumerIdentity.objects.get().project
        consume_event_quota(project, quantity=99999)
        response = self.client.get("/rapidapi/v1/usage/", **headers)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["event_quota"], 100000)
        self.assertEqual(response.data["events_remaining"], 1)
        consume_event_quota(project)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(project)
        headers = self.headers(subscription="CUSTOM")
        self.assertEqual(self.client.get("/rapidapi/v1/project/", **headers).status_code, 200)
        consume_event_quota(project, quantity=100001)
        response = self.client.get("/rapidapi/v1/usage/", **headers)
        self.assertIsNone(response.data["event_quota"])
        self.assertIsNone(response.data["events_remaining"])
