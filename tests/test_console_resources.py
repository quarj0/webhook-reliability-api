"""Control API destination/event coverage with role and project isolation."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import (
    Account,
    APIKey,
    DeliveryAttempt,
    Endpoint,
    Event,
    Project,
)


class ConsoleResourcesTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="developer@example.com", email="developer@example.com"
        )
        self.viewer = user_model.objects.create_user(
            username="viewer@example.com", email="viewer@example.com"
        )
        account = Account.objects.create(name="Primary", slug="primary")
        other = Account.objects.create(name="Other", slug="other")
        self.project = Project.objects.create(
            account=account, name="Production", slug="production"
        )
        self.staging = Project.objects.create(
            account=account, name="Staging", slug="staging"
        )
        self.private_project = Project.objects.create(
            account=other, name="Private", slug="private"
        )
        AccountMembership.objects.create(
            account=account, user=self.user, role=AccountMembership.Role.DEVELOPER
        )
        AccountMembership.objects.create(
            account=account, user=self.viewer, role=AccountMembership.Role.VIEWER
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Production receiver",
            url="https://example.com/hooks",
        )
        self.staging_endpoint = Endpoint.objects.create(
            project=self.staging,
            name="Staging receiver",
            url="https://example.com/staging",
        )
        self.private_endpoint = Endpoint.objects.create(
            project=self.private_project,
            name="Private receiver",
            url="https://example.com/private",
        )
        self.event = Event.objects.create(
            endpoint=self.endpoint,
            event_type="booking.confirmed",
            payload={"booking_id": "B-001"},
            status=Event.Status.FAILED,
        )
        DeliveryAttempt.objects.create(
            event=self.event, attempt_number=1, status_code=503, error="Unavailable"
        )
        Event.objects.create(
            endpoint=self.staging_endpoint,
            event_type="staging.message",
            payload={"environment": "staging"},
            status=Event.Status.DELIVERED,
        )
        Event.objects.create(
            endpoint=self.private_endpoint,
            event_type="private.message",
            payload={},
        )
        self.client = APIClient()
        self.authenticate(self.user)

    def authenticate(self, user):
        _, token = ControlToken.issue(
            user=user,
            name="Test session",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def path(self, suffix="", project=None):
        return f"/control/v1/projects/{project or self.project.pk}/{suffix}"

    def test_destinations_are_project_scoped_and_keep_signing_secrets_private(self):
        response = self.client.get(self.path("destinations/"))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], str(self.endpoint.pk))
        self.assertNotIn("signing_secret", str(response.data))
        other = self.client.get(
            self.path("destinations/", project=self.private_project.pk)
        )
        self.assertEqual(other.status_code, 404)
        self.assertEqual(
            self.client.get(
                self.path(f"destinations/{self.staging_endpoint.pk}/")
            ).status_code,
            404,
        )

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_destination_write_and_rotation_require_role(self, validate):
        payload = {"name": "New receiver", "url": "https://receiver.example.com/hook"}
        created = self.client.post(self.path("destinations/"), payload, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        self.assertIn("signing_secret", created.data)
        self.assertTrue(created.data["destination"]["id"])
        new_id = created.data["destination"]["id"]
        updated = self.client.patch(
            self.path(f"destinations/{new_id}/"), {"name": "Updated"}, format="json"
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["name"], "Updated")
        self.assertNotIn("signing_secret", str(updated.data))
        self.assertEqual(validate.call_count, 1)
        rotated = self.client.post(self.path(f"destinations/{new_id}/rotate-secret/"))
        self.assertEqual(rotated.status_code, 200, rotated.data)
        self.assertNotEqual(
            rotated.data["signing_secret"], created.data["signing_secret"]
        )
        self.assertEqual(
            self.client.post(
                self.path(f"destinations/{self.staging_endpoint.pk}/rotate-secret/")
            ).status_code,
            404,
        )
        self.authenticate(self.viewer)
        self.assertEqual(
            self.client.post(
                self.path("destinations/"), payload, format="json"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                self.path(f"destinations/{new_id}/"),
                {"name": "Forbidden"},
                format="json",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                self.path(f"destinations/{new_id}/rotate-secret/")
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get(self.path("destinations/")).status_code, 200)

    def test_events_are_filtered_scoped_paginated_and_detail_has_attempts(self):
        listed = self.client.get(self.path("events/"))
        self.assertEqual(listed.status_code, 200, listed.data)
        self.assertEqual(listed.data["count"], 1)
        self.assertGreaterEqual(listed.data["served_at"], listed.data["observed_at"])
        self.assertGreaterEqual(listed.data["observation_age_ms"], 0)
        self.assertEqual(listed.data["results"][0]["event_type"], "booking.confirmed")
        self.assertNotIn("payload", listed.data["results"][0])
        self.assertEqual(
            self.client.get(self.path("events/?status=invalid")).status_code, 400
        )
        self.assertEqual(
            self.client.get(self.path("events/?endpoint=not-a-uuid")).status_code, 400
        )
        detail = self.client.get(self.path(f"events/{self.event.pk}/"))
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertGreaterEqual(detail.data["served_at"], detail.data["observed_at"])
        self.assertGreaterEqual(detail.data["observation_age_ms"], 0)
        self.assertEqual(detail.data["payload"]["booking_id"], "B-001")
        self.assertEqual(len(detail.data["attempts"]), 1)
        self.assertEqual(
            self.client.get(
                self.path("events/", project=self.private_project.pk)
            ).status_code,
            404,
        )
        stats = self.client.get(self.path("delivery-stats/"))
        self.assertEqual(stats.status_code, 200, stats.data)
        self.assertEqual(stats.data["events"]["total"], 1)
        self.assertEqual(stats.data["events"]["failed"], 1)

    def test_go_inspector_observation_preserves_stale_timestamp_and_unknown_legacy(self):
        observed = timezone.now() - timedelta(seconds=2)
        event = {
            "id": str(self.event.pk), "endpoint": str(self.endpoint.pk),
            "replayed_from": None, "event_type": "booking.confirmed",
            "status": "failed", "attempt_count": 1, "next_attempt_at": None,
            "created_at": observed.isoformat(), "delivered_at": None,
            "transport": "http", "payload": {}, "attempts": [],
            "observed_at": observed.isoformat(),
        }
        page = {"count": 1, "results": [event], "observed_at": observed.isoformat()}
        with (
            patch("apps.events.go_history.uses_go_history", return_value=True),
            patch("apps.events.go_history._read", side_effect=lambda *args, **kw:
                  event if kw.get("event") else page),
        ):
            for path in (self.path("events/"), self.path(f"events/{self.event.pk}/")):
                result = self.client.get(path)
                self.assertEqual(result.status_code, 200, result.data)
                self.assertEqual(result.data["observed_at"], observed.isoformat())
                self.assertGreaterEqual(result.data["observation_age_ms"], 2000)
            del page["observed_at"]
            del event["observed_at"]
            for path in (self.path("events/"), self.path(f"events/{self.event.pk}/")):
                result = self.client.get(path)
                self.assertEqual(result.status_code, 200, result.data)
                self.assertIsNone(result.data["observed_at"])
                self.assertIsNone(result.data["observation_age_ms"])
                self.assertIsNotNone(result.data["served_at"])
            self.assertEqual(
                self.client.get(
                    self.path("events/", project=self.private_project.pk),
                ).status_code, 404,
            )

    @patch("apps.events.api_views.deliver_event.delay")
    def test_replay_requires_developer_and_stays_in_project(self, task):
        self.authenticate(self.viewer)
        self.assertEqual(
            self.client.post(self.path(f"events/{self.event.pk}/replay/")).status_code,
            403,
        )
        self.authenticate(self.user)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.path(f"events/{self.event.pk}/replay/"))
        self.assertEqual(response.status_code, 201, response.data)
        replay = Event.objects.get(pk=response.data["id"])
        self.assertEqual(replay.endpoint.project_id, self.project.pk)
        self.assertEqual(replay.replayed_from_id, self.event.pk)
        task.assert_called_once_with(str(replay.pk))
        self.assertEqual(
            self.client.post(
                self.path(
                    f"events/{self.event.pk}/replay/", project=self.private_project.pk
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(self.path(f"events/{replay.pk}/replay/")).status_code, 409
        )

    def test_unauthenticated_resources_return_401(self):
        self.client.credentials()
        self.assertEqual(self.client.get(self.path("destinations/")).status_code, 401)
        self.assertEqual(self.client.get(self.path("events/")).status_code, 401)

    def test_api_key_rotation_deletion_and_tenant_protection(self):
        original, raw = APIKey.issue(project=self.project, name="Integration")
        rotated = self.client.post(
            self.path(f"api-keys/{original.pk}/rotate/"),
            {"expires_days": 45},
            format="json",
        )
        self.assertEqual(rotated.status_code, 201, rotated.data)
        self.assertNotEqual(rotated.data["key"], raw)
        replacement = APIKey.objects.get(pk=rotated.data["api_key"]["id"])
        original.refresh_from_db()
        self.assertFalse(original.is_active)
        self.assertTrue(replacement.is_active)
        self.assertIsNotNone(replacement.expires_at)
        self.assertEqual(
            self.client.post(self.path(f"api-keys/{original.pk}/rotate/")).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                self.path(
                    f"api-keys/{replacement.pk}/rotate/",
                    project=self.private_project.pk,
                ),
                {"expires_days": 90},
                format="json",
            ).status_code,
            404,
        )
        self.authenticate(self.viewer)
        self.assertEqual(
            self.client.post(
                self.path(f"api-keys/{replacement.pk}/delete/")
            ).status_code,
            403,
        )
        self.authenticate(self.user)
        deleted = self.client.post(self.path(f"api-keys/{replacement.pk}/delete/"))
        self.assertEqual(deleted.status_code, 204, deleted.data)
        self.assertFalse(APIKey.objects.filter(pk=replacement.pk).exists())
        self.assertEqual(
            self.client.post(
                self.path(f"api-keys/{replacement.pk}/delete/")
            ).status_code,
            404,
        )
