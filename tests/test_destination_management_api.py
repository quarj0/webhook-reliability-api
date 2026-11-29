"""Destination edit/delete safeguards for the authenticated control plane."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, Endpoint, Event, Project


class DestinationManagementAPITests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(
            username="owner@example.com", email="owner@example.com"
        )
        self.viewer = users.objects.create_user(
            username="viewer@example.com", email="viewer@example.com"
        )
        account = Account.objects.create(name="Example", slug="example-destination-api")
        second = Account.objects.create(name="Other", slug="other-destination-api")
        self.project = Project.objects.create(
            account=account, name="Production", slug="production"
        )
        self.staging = Project.objects.create(
            account=account, name="Staging", slug="staging"
        )
        self.foreign = Project.objects.create(
            account=second, name="Other project", slug="production"
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER
        )
        AccountMembership.objects.create(
            account=account, user=self.viewer, role=AccountMembership.Role.VIEWER
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="test-only", confirmed_at=timezone.now()
        )
        self.destination = Endpoint.objects.create(
            project=self.project,
            name="Lodvex",
            url="https://lodvex.voteeasy.com/api/webhook/hookstride",
        )
        self.client = APIClient()
        self.authenticate(self.owner)

    def authenticate(self, user):
        _, token = ControlToken.issue(
            user=user,
            name="Tests",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=user == self.owner,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def endpoint_url(self, project=None, endpoint=None):
        return (
            f"/control/v1/projects/{project or self.project.pk}/destinations/"
            f"{endpoint or self.destination.pk}/"
        )

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_can_edit_name_and_https_url_without_rotating_secret(self, validate):
        secret = self.destination.signing_secret
        response = self.client.patch(
            self.endpoint_url(),
            {"name": "Updated Lodvex", "url": "https://receiver.example.org/webhook"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.name, "Updated Lodvex")
        self.assertEqual(self.destination.url, "https://receiver.example.org/webhook")
        self.assertEqual(self.destination.signing_secret, secret)
        self.assertNotIn("signing_secret", response.data)
        validate.assert_called_once()

    def test_invalid_url_and_read_only_fields_cannot_be_used_for_update(self):
        original = self.destination.url
        result = self.client.patch(
            self.endpoint_url(), {"url": "http://127.0.0.1/internal"}, format="json"
        )
        self.assertEqual(result.status_code, 400, result.data)
        ignored = self.client.patch(
            self.endpoint_url(),
            {"signing_secret": "attacker-chosen-value", "project": str(self.staging.pk)},
            format="json",
        )
        self.assertEqual(ignored.status_code, 200, ignored.data)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.url, original)
        self.assertNotEqual(self.destination.signing_secret, "attacker-chosen-value")
        self.assertEqual(self.destination.project_id, self.project.pk)

    def test_unused_destination_can_be_deleted(self):
        result = self.client.delete(self.endpoint_url())
        self.assertEqual(result.status_code, 204, result.data)
        self.assertFalse(Endpoint.objects.filter(pk=self.destination.pk).exists())

    def test_destination_with_delivery_history_must_be_paused_instead(self):
        event = Event.objects.create(
            endpoint=self.destination, event_type="webhook.test", payload={}
        )
        result = self.client.delete(self.endpoint_url())
        self.assertEqual(result.status_code, 409, result.data)
        self.assertIn("Pause it instead", result.data["detail"])
        self.assertTrue(Endpoint.objects.filter(pk=self.destination.pk).exists())
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())

    def test_cannot_edit_or_delete_destinations_in_other_projects(self):
        for project in (self.staging, self.foreign):
            edit = self.client.patch(
                self.endpoint_url(project=project.pk),
                {"name": "Wrong project"},
                format="json",
            )
            delete = self.client.delete(self.endpoint_url(project=project.pk))
            self.assertEqual(edit.status_code, 404)
            self.assertEqual(delete.status_code, 404)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.name, "Lodvex")

    def test_viewer_cannot_edit_or_delete(self):
        self.authenticate(self.viewer)
        patch = self.client.patch(
            self.endpoint_url(), {"name": "Viewer update"}, format="json"
        )
        delete = self.client.delete(self.endpoint_url())
        self.assertEqual(patch.status_code, 403)
        self.assertEqual(delete.status_code, 403)
        self.assertTrue(Endpoint.objects.filter(pk=self.destination.pk).exists())


    def health_snapshot(self):
        return {
            "project": str(self.project.pk),
            "destination": str(self.destination.pk),
            "active": True,
            "circuit_state": "open",
            "queued_count": 10000,
            "queued_count_capped": True,
            "consecutive_failures": 5,
            "dispatch_concurrency": 1,
            "observed_at": "2026-11-29T01:00:00Z",
            "circuit_open_until": "2026-11-29T01:05:00Z",
            "probe_until": None,
            "dispatch_blocked_until": None,
            "earliest_queue_availability_at": "2026-11-29T01:02:00Z",
            "secret": "must-not-be-forwarded",
        }

    @patch("apps.events.go_history._read")
    def test_recovery_health_membership_and_pause(self, read):
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            read.return_value = self.health_snapshot()
            response = self.client.get(self.endpoint_url() + "health/")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response["Cache-Control"], "no-store")
            self.assertNotIn("secret", response.data)
            self.assertEqual(response.data["queued_count"], 10000)
            self.assertTrue(response.data["queued_count_capped"])
            self.authenticate(self.viewer)
            self.destination.is_active = False
            self.destination.save(update_fields=["is_active"])
            response = self.client.get(self.endpoint_url() + "health/")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertFalse(response.data["active"])
            self.assertEqual(read.call_count, 2)
            for project in (self.staging, self.foreign):
                response = self.client.get(self.endpoint_url(project=project.pk) + "health/")
                self.assertEqual(response.status_code, 404)
            self.assertEqual(read.call_count, 2)

    @patch("apps.events.go_history._read")
    def test_recovery_health_unavailable_and_invalid_upstream(self, read):
        with self.settings(GO_DASHBOARD_PROJECT_ID=""):
            self.assertEqual(self.client.get(self.endpoint_url() + "health/").status_code, 404)
            read.assert_not_called()
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            for field, value in (
                ("project", str(self.foreign.pk)),
                ("destination", str(self.foreign.pk)),
                ("circuit_state", []),
                ("queued_count", True),
                ("queued_count", 10001),
                ("dispatch_concurrency", 9),
                ("observed_at", "2026-11-29T01:00:00"),
                ("probe_until", "invalid"),
                ("queued_count_capped", "true"),
            ):
                with self.subTest(field=field, value=value):
                    read.return_value = {**self.health_snapshot(), field: value}
                    response = self.client.get(self.endpoint_url() + "health/")
                    self.assertEqual(response.status_code, 503, response.data)
