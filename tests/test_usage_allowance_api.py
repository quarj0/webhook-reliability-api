"""Both usage APIs must report the same live workspace allowance."""
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.models import Account, APIKey, Project, UsageMonthly
from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota, current_period_start
from tests.project_fixtures import grant_test_team


class UsageAllowanceAPITests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Usage", slug="usage")
        self.user = get_user_model().objects.create_user(
            username="usage-owner", email="usage@example.test",
        )
        AccountMembership.objects.create(account=self.account, user=self.user, role="owner")
        self.project = create_project(account_id=self.account.pk, name="Primary", slug="primary")
        self.control = APIClient()
        self.control.force_authenticate(user=self.user)

    def reports(self, project):
        _, key = APIKey.issue(project=project, name="Usage test")
        legacy = APIClient()
        legacy.credentials(HTTP_AUTHORIZATION="Bearer " + key)
        response = legacy.get("/api/v1/usage/")
        self.assertEqual(response.status_code, 200, response.data)
        control = self.control.get(f"/control/v1/projects/{project.pk}/usage/")
        self.assertEqual(control.status_code, 200, control.data)
        direct = response.json()
        dashboard = control.json()
        allowance = dashboard["allowance"]
        self.assertEqual(direct, dashboard["current"])
        self.assertEqual(direct["allowance_window"], allowance["allowance_window"])
        self.assertEqual(direct["plan_events_remaining"], allowance["events_remaining"])
        self.assertEqual(direct["flex_credits_remaining"], allowance["flex_credits_remaining"])
        return direct, dashboard

    def test_team_usage_does_not_reset_on_calendar_boundary(self):
        start = datetime(2026, 11, 20, 12, tzinfo=UTC)
        end = start + timedelta(days=30)
        grant_test_team(self.account, self.project)
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
        ProjectSubscription.objects.filter(project=self.project).update(
            current_period_end=end + timedelta(days=30),
            metadata={"team_period_start": start.isoformat(), "team_period_used": 0},
        )
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=1)):
            sibling = create_project(account_id=self.account.pk, name="Second", slug="second")
            consume_event_quota(sibling, quantity=2)
            data, _ = self.reports(sibling)
            self.assertEqual(data["events_remaining"], 1)
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=15)):
            data, dashboard = self.reports(sibling)
            self.assertEqual(data["events_ingested"], 0)
            self.assertEqual(data["events_remaining"], 1)
            self.assertEqual(data["allowance_window"], "prepaid_period")
            self.assertEqual(dashboard["history"][-1]["events_ingested"], 2)
            self.assertEqual(dashboard["history"][-1]["events_remaining"], 1)
            consume_event_quota(sibling)
            data, _ = self.reports(sibling)
            self.assertEqual(data["events_remaining"], 0)
        with patch("django.utils.timezone.now", return_value=end):
            data, _ = self.reports(sibling)
            self.assertEqual(data["events_remaining"], 3)
            self.assertEqual(data["events_ingested"], 1)

    def test_free_monthly_quota_uses_approved_allowance(self):
        consume_event_quota(self.project, quantity=4)
        data, _ = self.reports(self.project)
        self.assertEqual(data["event_quota"], 50000)
        self.assertEqual(data["events_remaining"], 49996)
        self.assertEqual(data["allowance_window"], "calendar_month")
        self.assertIsNone(data["flex_credits_remaining"])

    def test_free_exhaustion_resets_only_at_next_calendar_month(self):
        quota = settings.CONTROL_DEFAULT_EVENT_QUOTA
        end = datetime(2026, 11, 30, 23, 59, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=end):
            consume_event_quota(self.project, quantity=quota)
            with self.assertRaises(EventQuotaExceeded):
                consume_event_quota(self.project)
            data, _ = self.reports(self.project)
            self.assertEqual(data["events_remaining"], 0)
        with patch("django.utils.timezone.now", return_value=end + timedelta(minutes=1)):
            consume_event_quota(self.project)
            data, _ = self.reports(self.project)
            self.assertEqual(data["events_remaining"], quota - 1)
            self.assertEqual(data["allowance_window"], "calendar_month")

    def test_flex_only_reports_available_credits(self):
        ProjectSubscription.objects.filter(project=self.project).update(
            provider="direct", plan_code="flex", status="active",
            metadata={"flex_credits": 10},
        )
        consume_event_quota(self.project, quantity=4)
        data, _ = self.reports(self.project)
        self.assertEqual(data["allowance_window"], "credits")
        self.assertIsNone(data["event_quota"])
        self.assertIsNone(data["plan_events_remaining"])
        self.assertEqual(data["events_remaining"], 6)

    def test_combined_team_and_flex_preserves_legacy_total(self):
        now = datetime(2026, 11, 20, 12, tzinfo=UTC)
        grant_test_team(self.account, self.project)
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
        ProjectSubscription.objects.filter(project=self.project).update(
            current_period_end=now + timedelta(days=30),
            metadata={"team_period_start": now.isoformat(), "team_period_used": 0},
        )
        with patch("django.utils.timezone.now", return_value=now):
            flex = create_project(account_id=self.account.pk, name="Flex", slug="flex")
            ProjectSubscription.objects.filter(project=flex).update(
                provider="direct", plan_code="flex", status="active",
                metadata={"flex_credits": 5},
            )
            consume_event_quota(flex, quantity=2)
            data, _ = self.reports(flex)
            self.assertEqual(data["plan_events_remaining"], 1)
            self.assertEqual(data["flex_credits_remaining"], 5)
            self.assertEqual(data["events_remaining"], 6)
            consume_event_quota(flex, quantity=3)
            data, _ = self.reports(flex)
            self.assertEqual(data["plan_events_remaining"], 0)
            self.assertEqual(data["flex_credits_remaining"], 3)
            self.assertEqual(data["events_remaining"], 3)


    def test_two_owned_free_workspaces_share_one_monthly_allowance(self):
        sibling = Account.objects.create(name="Second workspace", slug="second-workspace")
        AccountMembership.objects.create(account=sibling, user=self.user, role="owner")
        second = create_project(account_id=sibling.pk, name="Default", slug="default")
        limit = settings.CONTROL_DEFAULT_EVENT_QUOTA
        consume_event_quota(self.project, quantity=limit - 1)
        reported, _ = self.reports(second)
        self.assertEqual(reported["events_remaining"], 1)
        consume_event_quota(second)
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        with self.assertRaisesRegex(EventQuotaExceeded, "shared monthly"):
            consume_event_quota(second)
        reported, _ = self.reports(second)
        self.assertEqual(reported["events_remaining"], 0)

    def test_first_pool_debit_preserves_existing_free_usage(self):
        sibling = Account.objects.create(name="Second workspace", slug="second-workspace")
        AccountMembership.objects.create(account=sibling, user=self.user, role="owner")
        second = create_project(account_id=sibling.pk, name="Default", slug="default")
        limit = settings.CONTROL_DEFAULT_EVENT_QUOTA
        UsageMonthly.objects.create(
            project=self.project, period_start=current_period_start(),
            events_ingested=limit - 1, monthly_plan_events=limit - 1,
        )
        consume_event_quota(second)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(second)

    def test_membership_does_not_share_another_owners_free_allowance(self):
        sibling = Account.objects.create(name="Second workspace", slug="second-workspace")
        other = get_user_model().objects.create_user(username="other-workspace-owner")
        AccountMembership.objects.create(account=sibling, user=other, role="owner")
        AccountMembership.objects.create(account=sibling, user=self.user, role="admin")
        second = create_project(account_id=sibling.pk, name="Default", slug="default")
        consume_event_quota(self.project, quantity=settings.CONTROL_DEFAULT_EVENT_QUOTA)
        consume_event_quota(second)
        reported, _ = self.reports(second)
        self.assertEqual(reported["events_remaining"], settings.CONTROL_DEFAULT_EVENT_QUOTA - 1)

    def test_paid_usage_does_not_consume_the_owners_free_pool(self):
        team = Account.objects.create(name="Team workspace", slug="team-workspace")
        AccountMembership.objects.create(account=team, user=self.user, role="owner")
        paid = create_project(account_id=team.pk, name="Default", slug="default")
        grant_test_team(team, paid)
        consume_event_quota(paid)
        consume_event_quota(self.project)
        reported, _ = self.reports(self.project)
        self.assertEqual(reported["events_remaining"], settings.CONTROL_DEFAULT_EVENT_QUOTA - 1)
