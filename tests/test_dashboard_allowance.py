"""The dashboard and CLI must show the allowance enforced at event intake."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.webhooks.models import Account, Project, UsageMonthly
from apps.webhooks.usage import (
    EventCreditsExhausted,
    EventQuotaExceeded,
    consume_event_quota,
    current_period_start,
)


class DashboardAllowanceTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="allowance@example.test")
        self.account = Account.objects.create(name="Allowance", slug="allowance")
        self.member = AccountMembership.objects.create(
            user=self.user, account=self.account, role="owner"
        )
        self.project = Project.objects.create(
            account=self.account, name="Project", slug="project", monthly_event_quota=1000
        )
        self.subscription = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="free", status="active"
        )
        self.usage = UsageMonthly.objects.create(
            project=self.project, period_start=current_period_start(), events_ingested=42
        )
        self.client.force_authenticate(self.user)
        self.url = f"/control/v1/projects/{self.project.pk}/usage/"

    def facts(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.data["allowance"]

    def test_every_workspace_role_can_read_allowance_without_payment_or_secret_access(self):
        for role in AccountMembership.Role.values:
            with self.subTest(role=role):
                self.member.role = role
                self.member.save()
                facts = self.facts()
                self.assertEqual(facts["events_remaining"], 958)
                self.assertEqual(facts["effective_plan"], "free")
                self.assertEqual(UsageMonthly.objects.get(pk=self.usage.pk).events_ingested, 42)

    def test_expired_team_reports_free_allowance_even_before_expiry_maintenance(self):
        self.project.monthly_event_quota = 100000
        self.project.save()
        self.subscription.plan_code = "team"
        self.subscription.current_period_end = timezone.now() + timedelta(days=1)
        self.subscription.save()
        self.assertEqual(self.facts()["events_remaining"], 99958)
        self.subscription.current_period_end = timezone.now() - timedelta(seconds=1)
        self.subscription.save()
        self.assertEqual(self.facts()["events_remaining"], 958)
        self.assertEqual(self.facts()["effective_plan"], "free")
        self.usage.events_ingested = 1000
        self.usage.save()
        self.assertEqual(self.facts()["events_remaining"], 0)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.project)

    def test_flex_balance_matches_consumption_and_cannot_look_unlimited_when_cancelled(self):
        self.subscription.plan_code = "flex"
        self.subscription.metadata = {"flex_credits": 23}
        self.subscription.save()
        self.assertEqual(self.facts()["flex_credits_remaining"], 23)
        consume_event_quota(self.project)
        self.assertEqual(self.facts()["flex_credits_remaining"], 22)
        self.subscription.status = "cancelled"
        self.subscription.save(update_fields=["status"])
        self.assertEqual(self.facts()["flex_credits_remaining"], 0)
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(self.project)

    def test_foreign_or_inactive_membership_cannot_read_project_allowance(self):
        stranger = get_user_model().objects.create_user(username="stranger@example.test")
        self.client.force_authenticate(stranger)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_authenticate(self.user)
        self.member.is_active = False
        self.member.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)
