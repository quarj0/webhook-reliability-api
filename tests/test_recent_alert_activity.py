import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.activity import RECENT_LIMIT, recent_notification_rows
from apps.alerts.channels import FANOUT
from apps.alerts.models import AlertChannelDelivery, FailureAlertOutbox, RecoveryAlertOutbox
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, Endpoint, Event, Project

Status = FailureAlertOutbox.Status


class RecentAlertActivityTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="alert-activity-owner@example.net", email="private-owner@example.net",
        )
        self.viewer = user_model.objects.create_user(username="alert-activity-viewer@example.net")
        account = Account.objects.create(name="Alert activity", slug="alert-activity")
        other = Account.objects.create(name="Other tenant", slug="other-activity")
        self.project = Project.objects.create(account=account, name="Alerts", slug="alerts")
        self.other_project = Project.objects.create(account=other, name="Other", slug="other")
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Private destination", url="https://receiver.example.net",
        )
        self.other_endpoint = Endpoint.objects.create(
            project=self.other_project, name="Other destination", url="https://other.example.net",
        )
        for user, role in (
            (self.owner, AccountMembership.Role.OWNER),
            (self.viewer, AccountMembership.Role.VIEWER),
        ):
            AccountMembership.objects.create(account=account, user=user, role=role)
            UserMFA.objects.create(
                user=user, encrypted_secret="test-only", confirmed_at=timezone.now(),
            )
        self.client = APIClient()
        self.authenticate(self.owner)
        self.now = timezone.now()

    def authenticate(self, user):
        _, raw = ControlToken.issue(
            user=user, name="Tests", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)

    def path(self, project=None, *, recent=True):
        project = project or self.project
        return f"/control/v1/projects/{project.pk}/alerts/activity/" + ("recent/" if recent else "")

    def failure(self, channel, status, *, at, endpoint=None):
        endpoint = endpoint or self.endpoint
        event = Event.objects.create(
            endpoint=endpoint, event_type="private_event_type",
            payload={"secret": "private_payload_marker"}, status=Event.Status.FAILED,
        )
        parent = FailureAlertOutbox.objects.create(
            project=endpoint.project, owner=self.owner, event=event,
            recipient_email=self.owner.email, channel_kind=channel, status=status,
        )
        FailureAlertOutbox.objects.filter(pk=parent.pk).update(created_at=at)
        return parent

    def channel(self, parent, channel, status):
        key = "failure" if isinstance(parent, FailureAlertOutbox) else "recovery"
        return AlertChannelDelivery.objects.create(
            **{key: parent}, channel_kind=channel, status=status,
            channel_revision=uuid.uuid4(), sent_at=self.now if status == Status.SENT else None,
        )

    def test_reads_real_channel_outcomes_without_duplicate_parent_or_private_data(self):
        legacy = self.failure("email", Status.SENT, at=self.now - timedelta(minutes=3))
        suppressed = self.failure(FANOUT, Status.SUPPRESSED, at=self.now - timedelta(minutes=2))
        mixed = self.failure(FANOUT, Status.SENT, at=self.now - timedelta(minutes=1))
        slack = self.channel(mixed, "slack", Status.SENT)
        discord = self.channel(mixed, "discord", Status.EXHAUSTED)
        recovery = RecoveryAlertOutbox.objects.create(
            project=self.project, owner=self.owner, recipient_email=self.owner.email,
            channel_kind=FANOUT, sequence=1, destination_id=self.endpoint.pk,
            kind="delivery_recovered", observed_at=self.now,
        )
        teams = self.channel(recovery, "teams", Status.PENDING)
        outsider = self.failure(FANOUT, Status.SENT, at=self.now, endpoint=self.other_endpoint)
        outsider_delivery = self.channel(outsider, "webhook", Status.SENT)

        response = self.client.get(self.path())
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        rows = response.data["rows"]
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(set(by_id), {str(row.pk) for row in (
            slack, discord, teams, legacy, suppressed,
        )})
        self.assertEqual(rows[0]["id"], str(teams.pk))
        self.assertEqual(rows[0]["type"], "delivery_recovered")
        self.assertEqual(rows[-1]["id"], str(legacy.pk))
        self.assertEqual(by_id[str(discord.pk)]["status"], "exhausted")
        self.assertEqual(by_id[str(slack.pk)]["sent_at"], self.now.isoformat())
        self.assertIsNone(by_id[str(suppressed.pk)]["channel"])
        for row in rows:
            self.assertEqual(set(row), {"id", "type", "channel", "status", "created_at", "sent_at"})
        for sensitive in (
            self.owner.email, str(self.endpoint.pk), str(outsider_delivery.pk), self.endpoint.url,
            "private_event_type", "private_payload_marker", str(slack.channel_revision),
        ):
            self.assertNotIn(sensitive, str(response.data))
        aggregate = self.client.get(self.path(recent=False))
        self.assertEqual(aggregate.status_code, 200)
        self.assertEqual(len(aggregate.data["hours"]), 24)
        self.assertNotIn("rows", aggregate.data)

    def test_latest_sample_is_bounded_and_order_is_stable(self):
        parents = [
            self.failure(FANOUT, Status.SENT, at=self.now) for _ in range(RECENT_LIMIT + 2)
        ]
        for parent in parents:
            self.channel(parent, "email", Status.SENT)
            self.channel(parent, "teams", Status.PENDING)
        with self.assertNumQueries(3):
            first = recent_notification_rows(self.project.pk)
        self.assertEqual(len(first), RECENT_LIMIT)
        self.assertEqual(first, recent_notification_rows(self.project.pk))
        ids = [row["id"] for row in first]
        self.assertEqual(len(ids), len(set(ids)))

    def test_only_project_owner_can_read(self):
        self.assertEqual(self.client.get(self.path(self.other_project)).status_code, 404)
        self.authenticate(self.viewer)
        self.assertEqual(self.client.get(self.path()).status_code, 403)
