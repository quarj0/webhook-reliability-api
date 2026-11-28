from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIClient

from apps.controlplane.models import ProjectSubscription
from apps.projects.creation import create_project
from apps.security.passwordless import accept_invitation, send_invitation
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Account, APIKey, DeliveryAttempt, Endpoint, Event, Project
from apps.webhooks.serializers import UsageMonthlySerializer
from apps.webhooks.usage import (
    EventCreditsExhausted,
    EventQuotaExceeded,
    consume_event_quota,
    get_current_usage,
)
from tests.project_fixtures import grant_test_team


def project_for(account, name):
    return create_project(account_id=account.pk, name=name, slug=name)


class WorkspaceEntitlementTests(TestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Workspace", slug="workspace")
        self.project = project_for(self.workspace, "primary")

    def test_free_limit_survives_replacing_project_and_counts_legacy_projects(self):
        legacy = Project.objects.create(account=self.workspace, name="Legacy", slug="legacy")
        consume_event_quota(legacy, quantity=300)
        consume_event_quota(self.project, quantity=700)
        with self.assertRaises(PermissionDenied):
            project_for(self.workspace, "blocked")
        Project.objects.filter(account=self.workspace).update(is_active=False)
        replacement = project_for(self.workspace, "replacement")
        self.assertEqual(usage_snapshot(replacement)["events_remaining"], 0)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(replacement)

    def test_team_and_flex_share_purchased_credits_with_new_projects(self):
        grant_test_team(self.workspace, self.project)
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
        sibling = project_for(self.workspace, "team-child")
        self.assertIsNone(sibling.monthly_event_quota)
        consume_event_quota(sibling, quantity=2)
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 1)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(sibling, quantity=2)

        ProjectSubscription.objects.filter(project=self.project).update(
            plan_code="flex", metadata={"flex_credits": 2},
        )
        last = project_for(self.workspace, "flex-child")
        consume_event_quota(last)
        self.assertEqual(usage_snapshot(sibling)["flex_credits_remaining"], 1)
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(sibling, quantity=2)
        self.assertEqual(usage_snapshot(last)["flex_credits_remaining"], 1)
        consume_event_quota(sibling)
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(last)

    def test_team_period_crosses_month_and_resets_only_at_prepaid_boundary(self):
        from datetime import UTC, datetime

        start = datetime(2026, 11, 20, 12, tzinfo=UTC)
        end = start + timedelta(days=30)
        grant_test_team(self.workspace, self.project)
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
        ProjectSubscription.objects.filter(project=self.project).update(
            current_period_end=end + timedelta(days=30),
            metadata={"team_period_start": start.isoformat(), "team_period_used": 0},
        )
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=1)):
            sibling = project_for(self.workspace, "period-child")
            consume_event_quota(sibling, quantity=2)
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=15)):
            self.assertEqual(usage_snapshot(sibling)["events_remaining"], 1)
            with self.assertRaises(EventQuotaExceeded):
                consume_event_quota(sibling, quantity=2)
            consume_event_quota(sibling)
            self.assertEqual(usage_snapshot(sibling)["events_remaining"], 0)
        with patch("django.utils.timezone.now", return_value=end):
            self.assertEqual(usage_snapshot(sibling)["events_remaining"], 3)
            consume_event_quota(sibling)
            self.assertEqual(usage_snapshot(sibling)["events_remaining"], 2)

    def test_legacy_usage_matches_paid_period_and_flex_across_months(self):
        from datetime import UTC, datetime

        start = datetime(2026, 11, 20, 12, tzinfo=UTC)
        end = start + timedelta(days=30)
        with patch("django.utils.timezone.now", return_value=start):
            grant_test_team(self.workspace, self.project)
            Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
            ProjectSubscription.objects.filter(project=self.project).update(
                current_period_end=end + timedelta(days=30),
                metadata={"team_period_start": start.isoformat(), "team_period_used": 0},
            )
            flex = project_for(self.workspace, "flex-balance")
            ProjectSubscription.objects.filter(project=flex).update(
                plan_code="flex", metadata={"flex_credits": 2},
            )
            _, key = APIKey.issue(project=flex, name="Usage test")
            consume_event_quota(flex, quantity=2)
            november = get_current_usage(flex)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer " + key)
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=15)):
            response = client.get("/api/v1/usage/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["event_quota"], 3)
            self.assertEqual(response.data["events_remaining"], 3)
            self.assertEqual(response.data["flex_credits_remaining"], 2)
            self.assertEqual(response.data["allowance_window"], "prepaid_period")
            self.assertEqual(response.data["events_ingested"], 0)
            self.assertEqual(usage_snapshot(flex)["events_remaining"], 1)
            historical = UsageMonthlySerializer(november).data
            self.assertEqual(historical["events_ingested"], 2)
            self.assertIsNone(historical["events_remaining"])
            self.assertIsNone(historical["allowance_window"])
            consume_event_quota(flex, quantity=2)
            self.assertEqual(client.get("/api/v1/usage/").data["events_remaining"], 1)
        with patch("django.utils.timezone.now", return_value=end):
            data = client.get("/api/v1/usage/").data
            self.assertEqual(data["events_remaining"], 4)
            self.assertEqual(data["flex_credits_remaining"], 1)
        with patch("django.utils.timezone.now", return_value=end + timedelta(days=30)):
            data = client.get("/api/v1/usage/").data
            self.assertEqual(data["workspace_plan"], "flex")
            self.assertEqual(data["events_remaining"], 1)
            self.assertEqual(data["allowance_window"], "credits")
            self.assertIsNone(data["event_quota"])

    @patch("apps.security.passwordless._mail")
    def test_invitations_blocked_on_free_and_existing_invite_blocked_after_downgrade(self, mail):
        users = get_user_model()
        owner = users.objects.create_user(username="owner", email="owner@example.test")
        invitee = users.objects.create_user(username="invitee", email="invitee@example.test")
        args = dict(account=self.workspace, email=invitee.email, role="viewer",
                    invited_by=owner, base_url="https://example.test")
        with self.assertRaises(PermissionDenied):
            send_invitation(**args)
        mail.assert_not_called()
        grant_test_team(self.workspace, self.project)
        invitation = send_invitation(**args)
        token = mail.call_args.args[2].split("token=", 1)[1].split()[0]
        ProjectSubscription.objects.filter(project=self.project).update(status="past_due")
        with self.assertRaises(ValidationError):
            accept_invitation(token=token, user=invitee)
        invitation.refresh_from_db()
        self.assertIsNone(invitation.accepted_at)


class WorkspaceConcurrencyTests(TransactionTestCase):
    def test_two_projects_racing_for_last_team_unit(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row-lock verification requires PostgreSQL.")
        account = Account.objects.create(name="Meter", slug="meter")
        first = project_for(account, "first")
        grant_test_team(account, first)
        Project.objects.filter(pk=first.pk).update(monthly_event_quota=1)
        second = project_for(account, "second")
        barrier = Barrier(2)

        def accept(project_id):
            close_old_connections()
            try:
                project = Project.objects.get(pk=project_id)
                barrier.wait(timeout=5)
                consume_event_quota(project)
                return True
            except EventQuotaExceeded:
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(2) as workers:
            outcomes = list(workers.map(accept, [first.pk, second.pk]))
        self.assertEqual(sorted(outcomes), [False, True])
        self.assertEqual(usage_snapshot(first)["events_remaining"], 0)


class LogRetentionTests(TestCase):
    def test_plan_windows_completion_age_and_pruned_idempotency(self):
        now = timezone.now()
        events = {}
        for name, plan, age in [
            ("free", "free", 8), ("flex", "flex", 8), ("team", "team", 31),
            ("old-flex", "flex", 31), ("old-team", "team", 91),
        ]:
            account = Account.objects.create(name=name, slug=name)
            project = project_for(account, name)
            ProjectSubscription.objects.filter(project=project).update(plan_code=plan)
            endpoint = Endpoint.objects.create(project=project, name=name, url="https://example.com")
            event = Event.objects.create(
                endpoint=endpoint, event_type="retention.sample", status="delivered",
                payload={"sample": True}, idempotency_key="retained-key",
                delivered_at=now - timedelta(days=age),
            )
            Event.objects.filter(pk=event.pk).update(created_at=now - timedelta(days=age + 5))
            events[name] = event

        recent_failure = Event.objects.create(
            endpoint=events["free"].endpoint, event_type="new.failure", status="failed", payload={},
        )
        pending = Event.objects.create(
            endpoint=events["free"].endpoint, event_type="old.pending", payload={},
        )
        Event.objects.filter(pk__in=[recent_failure.pk, pending.pk]).update(
            created_at=now - timedelta(days=100),
        )
        DeliveryAttempt.objects.create(event=recent_failure, attempt_number=1)
        call_command("prune_webhook_data", verbosity=0)
        remaining = set(Event.objects.values_list("pk", flat=True))
        self.assertEqual(
            remaining, {events["flex"].pk, events["team"].pk, recent_failure.pk, pending.pk},
        )

        retired = events["free"]
        _, key = APIKey.issue(project=retired.endpoint.project, name="Fixture")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer " + key, HTTP_IDEMPOTENCY_KEY="retained-key")
        request = {
            "endpoint": str(retired.endpoint_id), "event_type": retired.event_type,
            "payload": retired.payload,
        }
        duplicate = client.post("/api/v1/events/", request, format="json")
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["id"], str(retired.pk))
        self.assertNotIn("payload", duplicate.json())
        conflict = client.post("/api/v1/events/", {**request, "payload": {}}, format="json")
        self.assertEqual(conflict.status_code, 409)
        self.assertFalse(retired.endpoint.project.usage_months.exists())
