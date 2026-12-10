"""Control API metrics must respect workspace/project membership."""

import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


class ControlDeliveryMetricsTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(
            username="metrics.owner@example.test", email="metrics.owner@example.test",
        )
        self.outsider = users.objects.create_user(
            username="metrics.outsider@example.test", email="metrics.outsider@example.test",
        )
        account = Account.objects.create(name="Metrics Control", slug="metrics-control")
        self.project = Project.objects.create(
            account=account, name="Primary", slug="primary",
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.VIEWER,
        )
        other = Account.objects.create(name="Metrics Other", slug="metrics-other")
        self.private_project = Project.objects.create(
            account=other, name="Private", slug="private",
        )
        endpoint = Endpoint.objects.create(
            project=self.project, name="Public", url="https://example.com/hook",
        )
        private_endpoint = Endpoint.objects.create(
            project=self.private_project, name="Private", url="https://example.org/hook",
        )
        event = Event.objects.create(
            endpoint=endpoint, event_type="order.created", payload={"secret": "redacted"},
            status=Event.Status.DELIVERED, attempt_count=2,
        )
        DeliveryAttempt.objects.create(
            event=event, attempt_number=1, status_code=503, duration_ms=120,
        )
        DeliveryAttempt.objects.create(
            event=event, attempt_number=2, status_code=204, duration_ms=30,
        )
        other_event = Event.objects.create(
            endpoint=private_endpoint, event_type="private.event", payload={},
            status=Event.Status.FAILED, attempt_count=1,
        )
        DeliveryAttempt.objects.create(
            event=other_event, attempt_number=1, status_code=500, duration_ms=950,
        )
        self.client = APIClient()

    def authenticate(self, user):
        _, secret = ControlToken.issue(
            user=user, name="Read-only metrics",
            expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {secret}")

    def path(self, project):
        return f"/control/v1/projects/{project.id}/delivery-metrics/"

    def test_viewer_can_read_own_project_metrics(self):
        self.authenticate(self.owner)
        response = self.client.get(self.path(self.project), {"days": "7"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["events"]["total"], 1)
        self.assertEqual(response.data["trend"]["interval"], "day")
        self.assertEqual(sum(row["total"] for row in response.data["trend"]["buckets"]), 1)
        self.assertEqual(response.data["events"]["recovered_after_retry"], 1)
        self.assertEqual(response.data["attempts"]["total"], 2)
        self.assertEqual(response.data["attempts"]["mean_duration_ms"], 75.0)
        self.assertNotIn("redacted", str(response.data))
        self.assertNotIn("example.org", str(response.data))

    def test_generated_chart_contract_from_django_http(self):
        self.authenticate(self.owner)
        fixtures = {}
        for days, interval in (("1", "hour"), ("7", "day")):
            response = self.client.get(self.path(self.project), {"days": days})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["trend"]["interval"], interval)
            self.assertEqual(response.data["events"]["total"], 1)
            self.assertEqual(response.data["events"]["delivered"], 1)
            self.assertEqual(response.data["events"]["failed"], 0)
            fixtures[days] = {
                key: response.data[key] for key in ("window", "events", "attempts", "trend")
            }
        if output := os.getenv("HOOKSTRIDE_DJANGO_ANALYTICS_CONTRACT_FILE"):
            with Path(output).open("x", encoding="utf-8") as stream:
                json.dump(fixtures, stream, cls=DjangoJSONEncoder)

    def test_go_history_forwards_only_the_project_trend_contract(self):
        self.authenticate(self.owner)
        go = {
            "project": str(self.project.id),
            "window": {},
            "events": {},
            "attempts": {},
            "queue": {},
            "notes": {},
            "trend": {
                "interval": "day",
                "buckets": [{
                    "start": "2026-06-07T00:00:00Z",
                    "total": 2,
                    "delivered": 1,
                    "failed": 1,
                    "pending": 0,
                    "unexpected": "not forwarded",
                }],
            },
        }
        with (
            patch("apps.events.go_history.uses_go_history", return_value=True),
            patch("apps.events.go_history._read", return_value=go),
        ):
            response = self.client.get(self.path(self.project), {"days": "7"})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["trend"]["buckets"][0]["total"], 2)
            self.assertNotIn("unexpected", response.data["trend"]["buckets"][0])
            del go["trend"]
            legacy = self.client.get(self.path(self.project), {"days": "7"})
            self.assertEqual(legacy.status_code, 200, legacy.data)
            self.assertNotIn("trend", legacy.data)

    def test_other_tenant_cannot_view_metrics(self):
        self.authenticate(self.owner)
        response = self.client.get(self.path(self.private_project))
        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_and_outsider_cannot_view_metrics(self):
        self.assertEqual(self.client.get(self.path(self.project)).status_code, 401)
        self.authenticate(self.outsider)
        self.assertEqual(self.client.get(self.path(self.project)).status_code, 404)

    def test_invalid_windows_fail_without_leaking_membership(self):
        self.authenticate(self.owner)
        invalid = self.client.get(self.path(self.project), {"days": "10000"})
        self.assertEqual(invalid.status_code, 400)
        forbidden = self.client.get(self.path(self.private_project), {"days": "10000"})
        self.assertEqual(forbidden.status_code, 404)
