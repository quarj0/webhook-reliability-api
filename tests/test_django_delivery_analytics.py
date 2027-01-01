from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    ProjectSubscription,
    ProjectSubscriptionSecurityEpoch,
)
from apps.events.local_analytics import local_analytics
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


@skipUnless(connection.vendor == "postgresql", "retained analytics uses PostgreSQL")
class DjangoDeliveryAnalyticsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("django-analytics")
        account = Account.objects.create(name="Analytics", slug="django-analytics")
        foreign = Account.objects.create(name="Other", slug="django-analytics-other")
        self.project = Project.objects.create(account=account, name="Owned", slug="owned")
        self.other = Project.objects.create(account=foreign, name="Other", slug="other")
        self.member = AccountMembership.objects.create(
            account=account, user=self.user, role=AccountMembership.Role.VIEWER,
        )
        self.now = timezone.now()
        self.token, raw = ControlToken.issue(
            user=self.user, name="Fixture", expires_at=self.now + timedelta(hours=1),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)

    def team(self):
        sub = ProjectSubscription.objects.create(
            project=self.project, provider=ProjectSubscription.Provider.DIRECT,
            status=ProjectSubscription.Status.ACTIVE, plan_code="team",
            current_period_end=self.now + timedelta(days=1),
        )
        ProjectSubscriptionSecurityEpoch.objects.get_or_create(subscription=sub)

    def url(self, project):
        return f"/control/v2/projects/{project.pk}/advanced-analytics/?window=24h"

    def delivery(self, project, *, code):
        endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://receiver.example.test/webhook",
        )
        event = Event.objects.create(
            endpoint=endpoint, event_type="fixture.created",
            payload={"private": "never-in-analytics"}, status=Event.Status.DELIVERED,
        )
        now = timezone.now()
        Event.objects.filter(pk=event.pk).update(
            created_at=now - timedelta(minutes=5), delivered_at=now - timedelta(minutes=4),
        )
        DeliveryAttempt.objects.create(
            event=event, attempt_number=1, status_code=code, duration_ms=45,
            receiver_response_ms=20, response_body="never-in-analytics",
        )

    def test_existing_report_reads_only_the_owned_team_project(self):
        self.assertEqual(self.client.get(self.url(self.project)).status_code, 403)
        self.team()
        self.delivery(self.project, code=204)
        self.delivery(self.other, code=202)
        with patch("apps.events.go_history.advanced_analytics") as go_read:
            result = self.client.get(self.url(self.project))
            self.assertEqual(result.status_code, 200, result.data)
            go_read.assert_not_called()
        current = result.data["current"]
        self.assertEqual(current["events"]["accepted"], 1)
        self.assertEqual(current["http_status"], [{"status": 204, "count": 1}])
        self.assertEqual(current["latency"]["dispatch_ms"]["p50"], 45)
        self.assertNotIn(b"never-in-analytics", result.content)
        self.assertEqual(self.client.get(self.url(self.other)).status_code, 404)

    def test_membership_revocation_during_aggregate_discards_result(self):
        self.team()

        def revoke(*args, **kwargs):
            snapshot = local_analytics(*args, **kwargs)
            AccountMembership.objects.filter(pk=self.member.pk).update(is_active=False)
            return snapshot

        with patch("apps.events.advanced_analytics.local_analytics", side_effect=revoke):
            result = self.client.get(self.url(self.project))
        self.assertEqual(result.status_code, 404)
        self.assertNotIn("current", result.data)
