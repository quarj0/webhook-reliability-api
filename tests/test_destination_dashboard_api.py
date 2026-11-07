"""Destination changes from the dashboard must preserve tenant isolation and history."""

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership
from apps.controlplane.passwordless import verified_user
from apps.ingress.models import EventRoute
from apps.webhooks.models import Endpoint, Event, Project


@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=")
class DestinationDashboardAPITests(TestCase):
    def setUp(self):
        self.user = verified_user(email="dest-owner@example.com", workspace_name="Example team")
        self.project = Project.objects.get(account__name="Example team")
        self.destination = Endpoint.objects.create(
            project=self.project,
            name="Lodvex",
            url="https://lodvex.example.com/hookstride",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.path = (
            f"/control/v1/projects/{self.project.id}/destinations/{self.destination.id}/"
        )

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_patch_updates_url_and_name_without_rotating_secret(self, validator):
        secret = self.destination.signing_secret
        response = self.client.patch(
            self.path,
            {"name": "Lodvex receiver", "url": "https://receiver.example.net/hookstride"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.name, "Lodvex receiver")
        self.assertEqual(self.destination.url, "https://receiver.example.net/hookstride")
        self.assertEqual(self.destination.signing_secret, secret)
        self.assertNotIn("signing_secret", response.data)
        validator.assert_called_once()

    def test_patch_rejects_non_https_url(self):
        response = self.client.patch(
            self.path, {"url": "http://127.0.0.1/hookstride"}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.url, "https://lodvex.example.com/hookstride")

    def test_delete_unused_destination(self):
        response = self.client.delete(self.path)
        self.assertEqual(response.status_code, 204, response.data)
        self.assertFalse(Endpoint.objects.filter(pk=self.destination.pk).exists())

    def test_delete_preserves_delivery_history(self):
        event = Event.objects.create(
            endpoint=self.destination,
            event_type="lodvex.test",
            payload={"test": True},
        )
        response = self.client.delete(self.path)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertIn("Pause it instead", response.data["detail"])
        self.assertTrue(Endpoint.objects.filter(pk=self.destination.pk).exists())
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())

    def test_delete_preserves_incoming_route_references(self):
        from apps.ingress.models import IncomingSource

        source = IncomingSource.objects.create(
            project=self.project,
            name="Test source",
            provider="custom",
            signing_secret="test-source-secret",
        )
        EventRoute.objects.create(source=source, endpoint=self.destination)
        response = self.client.delete(self.path)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertTrue(Endpoint.objects.filter(pk=self.destination.pk).exists())

    def test_viewer_cannot_edit_or_delete(self):
        AccountMembership.objects.filter(user=self.user, account=self.project.account).update(
            role=AccountMembership.Role.VIEWER
        )
        patched = self.client.patch(self.path, {"name": "Not allowed"}, format="json")
        deleted = self.client.delete(self.path)
        self.assertEqual(patched.status_code, 403)
        self.assertEqual(deleted.status_code, 403)
        self.destination.refresh_from_db()
        self.assertEqual(self.destination.name, "Lodvex")

    def test_other_project_destination_is_not_accessible(self):
        another = verified_user(email="dest-other@example.com", workspace_name="Other team")
        foreign_project = Project.objects.get(account__memberships__user=another)
        foreign_destination = Endpoint.objects.create(
            project=foreign_project,
            name="Other receiver",
            url="https://other.example.net/hooks",
        )
        path = (
            f"/control/v1/projects/{self.project.id}/destinations/{foreign_destination.id}/"
        )
        self.assertEqual(self.client.patch(path, {"name": "Bad"}, format="json").status_code, 404)
        self.assertEqual(self.client.delete(path).status_code, 404)
        foreign_destination.refresh_from_db()
        self.assertEqual(foreign_destination.name, "Other receiver")
