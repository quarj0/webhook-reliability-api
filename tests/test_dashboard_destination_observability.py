import os
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


class DestinationObservabilityTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="observability@example.test", email="observability@example.test",
        )
        account = Account.objects.create(name="Observability", slug="observability")
        AccountMembership.objects.create(
            account=account, user=user, role=AccountMembership.Role.VIEWER,
        )
        self.project = Project.objects.create(account=account, name="Primary", slug="primary")
        peer_account = Account.objects.create(name="Peer", slug="observability-peer")
        peer = Project.objects.create(account=peer_account, name="Peer", slug="peer")
        self.first = Endpoint.objects.create(
            project=self.project, name="First", url="https://example.com",
        )
        self.second = Endpoint.objects.create(
            project=self.project, name="Second", url="https://example.com",
        )
        self.peer = Endpoint.objects.create(project=peer, name="Peer", url="https://example.com")
        done = Event.objects.create(
            endpoint=self.first, event_type="test", payload={}, status=Event.Status.DELIVERED,
        )
        DeliveryAttempt.objects.create(
            event=done, attempt_number=1, status_code=200, receiver_response_ms=40,
        )
        Event.objects.create(
            endpoint=self.first, event_type="test", payload={}, status=Event.Status.FAILED,
        )
        Event.objects.create(endpoint=self.first, event_type="test", payload={})
        Event.objects.create(
            endpoint=self.peer, event_type="test", payload={}, status=Event.Status.FAILED,
        )
        self.path = f"/control/v2/projects/{self.project.pk}/destinations/observability/"
        self.client = APIClient()
        _, token = ControlToken.issue(
            user=user, name="Dashboard session", expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_authorized_batch_counts_and_recovery_fields(self):
        with patch("apps.destinations.observability.plan_feature_available", return_value=True):
            response = self.client.get(self.path, {
                "destination": [str(self.first.pk), str(self.second.pk)],
            })
        self.assertEqual(response.status_code, 200, response.data)
        rows = {row["destination"]: row for row in response.data["results"]}
        self.assertEqual(rows[str(self.first.pk)]["total"], 3)
        self.assertEqual(rows[str(self.first.pk)]["terminal_success_rate"], 50)
        self.assertEqual(rows[str(self.first.pk)]["mean_receiver_response_ms"], 40)
        self.assertEqual(rows[str(self.first.pk)]["queued_count"], 1)
        self.assertIsNotNone(rows[str(self.first.pk)]["oldest_queued_age_seconds"])
        self.assertIsNone(rows[str(self.first.pk)]["circuit_state"])
        self.assertEqual(rows[str(self.second.pk)]["total"], 0)
        self.assertIsNone(rows[str(self.second.pk)]["mean_receiver_response_ms"])
        self.assertIsNone(rows[str(self.second.pk)]["terminal_success_rate"])

    def test_plan_and_resource_scope(self):
        with patch("apps.destinations.observability.plan_feature_available", return_value=False):
            response = self.client.get(self.path, {"destination": str(self.first.pk)})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["recovery_available"])
        self.assertIsNone(response.data["results"][0]["queued_count"])
        response = self.client.get(
            self.path, {"destination": [str(self.first.pk), str(self.peer.pk)]},
        )
        self.assertEqual(response.status_code, 404)

    def test_go_scope_mismatch_fails_closed(self):
        with (
            patch("apps.events.go_history.uses_go_history", return_value=True),
            patch("apps.events.go_history._read_v3", return_value={
                "project": str(self.project.pk), "observed_at": timezone.now().isoformat(),
                "results": [{"destination": str(self.peer.pk)}],
            }),
        ):
            response = self.client.get(self.path, {"destination": str(self.first.pk)})
        self.assertEqual(response.status_code, 503)

    @patch.dict(os.environ, {"HOOKSTRIDE_DESTINATION_PACING": "verified-v1"})
    def test_persisted_testing_project_cannot_read_production_observability_or_throughput(self):
        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("Stored future Testing scope requires rollback-only PostgreSQL fixture.")
        # The deployed production-only constraint remains. TestCase rolls this DDL
        # back; the authenticated same-workspace project exercises the actual fence.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute(
                "ALTER TABLE webhooks_project DROP CONSTRAINT "
                "wh_project_environment_production_only"
            )
        testing = Project.objects.create(
            account=self.project.account, name="Testing fixture", slug="testing-metrics",
            environment=Project.Environment.TESTING,
        )
        endpoint = Endpoint.objects.create(
            project=testing, name="Testing destination", url="https://example.com",
        )
        from uuid import uuid4

        Project.objects.filter(pk=testing.pk).update(django_admission_epoch=uuid4())
        rate = f"/control/v2/projects/{testing.pk}/destinations/{endpoint.pk}/rate-limit/"
        self.assertEqual(self.client.get(rate).status_code, 404)
        self.assertEqual(self.client.post(rate, {}, format="json").status_code, 404)
        with (
            patch("apps.events.go_history._read_v3") as go_read,
            patch("apps.events.go_history._read") as health_read,
            patch("apps.destinations.observability._legacy_observations") as legacy_obs,
            patch("apps.events.throughput.retained_throughput") as legacy_throughput,
        ):
            response = self.client.get(
                f"/control/v2/projects/{testing.pk}/destinations/observability/",
                {"destination": str(endpoint.pk)},
            )
            self.assertEqual(response.status_code, 404)
            response = self.client.get(f"/control/v2/projects/{testing.pk}/delivery-throughput/")
            self.assertEqual(response.status_code, 404)
            response = self.client.get(
                f"/control/v2/projects/{testing.pk}/destinations/{endpoint.pk}/health/"
            )
            self.assertEqual(response.status_code, 404)
        health_read.assert_not_called()
        go_read.assert_not_called()
        legacy_obs.assert_not_called()
        legacy_throughput.assert_not_called()
