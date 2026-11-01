"""Dashboard destination lifecycle, project isolation, and safe delivery tests."""

import time
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.controlplane.mfa import _totp
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import Endpoint, Event, Project


class DashboardDestinationTests(TestCase):
    def setUp(self):
        self.user = verified_user(
            email="destinations@example.com", workspace_name="First workspace"
        )
        self.project = Project.objects.get(account__name="First workspace")
        self.client.force_login(self.user)
        response = self.client.post("/app/mfa/setup/start/", secure=True)
        code = _totp(response.json()["secret"], int(time.time()) // 30)
        self.assertEqual(
            self.client.post(
                "/app/mfa/setup/confirm/", {"code": code}, secure=True
            ).status_code,
            200,
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Booking receiver",
            url="https://api.example.com/webhooks/hookstride/",
        )

    def _post(self, route, **kwargs):
        return self.client.post(
            reverse(route),
            {
                "project_id": str(self.project.pk),
                "endpoint_id": str(self.endpoint.pk),
                **kwargs,
            },
            secure=True,
        )

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_edit_destination_name_and_url_without_rotating_secret(self, validate):
        original_secret = self.endpoint.signing_secret
        response = self._post(
            "console-update-endpoint",
            name="Updated receiver",
            url="https://api.example.org/webhooks/new/",
        )
        self.assertEqual(response.status_code, 302)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.name, "Updated receiver")
        self.assertEqual(self.endpoint.url, "https://api.example.org/webhooks/new/")
        self.assertEqual(self.endpoint.signing_secret, original_secret)
        validate.assert_called_once()
        page = self.client.get(reverse("console"), secure=True)
        self.assertContains(page, "Updated receiver")
        self.assertContains(page, "Send test event")
        self.assertContains(page, "Pause destination")
        self.assertContains(page, "Delete destination")

    def test_pause_and_enable_control_new_events(self):
        paused = self._post("console-endpoint-status", state="paused")
        self.assertEqual(paused.status_code, 302)
        self.endpoint.refresh_from_db()
        self.assertFalse(self.endpoint.is_active)
        self.assertContains(
            self.client.get(reverse("console"), secure=True),
            "Enable destination",
        )
        test = self._post("console-send-test")
        self.assertEqual(test.status_code, 404)
        self.assertEqual(Event.objects.count(), 0)
        enabled = self._post("console-endpoint-status", state="active")
        self.assertEqual(enabled.status_code, 302)
        self.endpoint.refresh_from_db()
        self.assertTrue(self.endpoint.is_active)

    def test_test_delivery_is_real_signed_event_with_activity_record(self):
        with (
            patch("apps.controlplane.dashboard.deliver_event.delay") as worker,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self._post("console-send-test")
        self.assertEqual(response.status_code, 302)
        event = Event.objects.get()
        self.assertEqual(event.endpoint_id, self.endpoint.id)
        self.assertEqual(event.event_type, "webhook.test")
        worker.assert_called_once_with(str(event.pk))

    def test_delete_only_unused_destination_preserves_delivery_history(self):
        unused = self._post("console-delete-endpoint")
        self.assertEqual(unused.status_code, 302)
        self.assertFalse(Endpoint.objects.filter(pk=self.endpoint.pk).exists())

        protected = Endpoint.objects.create(
            project=self.project,
            name="Used receiver",
            url="https://api.example.com/used",
        )
        Event.objects.create(
            endpoint=protected, event_type="booking.confirmed", payload={}
        )
        self.endpoint = protected
        result = self._post("console-delete-endpoint")
        self.assertEqual(result.status_code, 302)
        self.assertTrue(Endpoint.objects.filter(pk=protected.pk).exists())
        self.assertEqual(Event.objects.filter(endpoint=protected).count(), 1)
        self.assertContains(
            self.client.get(reverse("console"), secure=True),
            "Pause it instead to preserve delivery history",
        )

    def test_rejects_other_projects_destinations_for_mutations(self):
        second_user = verified_user(
            email="second@example.com", workspace_name="Other workspace"
        )
        other = Project.objects.get(account__memberships__user=second_user)
        outsider_endpoint = Endpoint.objects.create(
            project=other, name="Other", url="https://example.com/webhooks"
        )
        self.endpoint = outsider_endpoint
        for route, data in (
            ("console-update-endpoint", {"name": "Bad", "url": "https://example.com"}),
            ("console-endpoint-status", {"state": "paused"}),
            ("console-delete-endpoint", {}),
            ("console-send-test", {}),
        ):
            response = self._post(route, **data)
            self.assertEqual(response.status_code, 404)
        outsider_endpoint.refresh_from_db()
        self.assertEqual(outsider_endpoint.name, "Other")
        self.assertTrue(outsider_endpoint.is_active)
        self.assertEqual(Event.objects.count(), 0)
