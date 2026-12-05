from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.renewal import workspace_team_change
from apps.controlplane.models import AccountMembership, BillingRecord, ProjectSubscription
from apps.webhooks.models import Account, Project


class WorkspaceTeamDowngradeTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Team", slug="downgrade-team")
        self.other = Account.objects.create(name="Other", slug="downgrade-other")
        self.owner = get_user_model().objects.create_user(username="downgrade-owner")
        self.viewer = get_user_model().objects.create_user(username="downgrade-viewer")
        AccountMembership.objects.create(account=self.account, user=self.owner, role="owner")
        AccountMembership.objects.create(account=self.account, user=self.viewer, role="viewer")
        self.now = timezone.now()
        self.first = self.make_plan(self.account, "first", "team", 4, {"renewal_token": "test"})
        self.last = self.make_plan(self.account, "last", "team", 12, {"renewal_reference": "test"})
        self.flex = self.make_plan(self.account, "flex", "flex", None, {"flex_credits": 120})
        self.free = self.make_plan(
            self.account, "free", "free", None,
            {"renewal_reference": "pending-on-free", "renewal_consent": "test"},
        )
        self.foreign = self.make_plan(self.other, "other", "team", 8, {"renewal_token": "other"})
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def make_plan(self, account, name, plan, days, metadata):
        project = Project.objects.create(account=account, name=name, slug=name)
        return ProjectSubscription.objects.create(
            project=project,
            provider="direct",
            plan_code=plan,
            current_period_end=self.now + timedelta(days=days) if days is not None else None,
            metadata=metadata,
        )

    def url(self, subscription):
        return f"/control/v1/projects/{subscription.project_id}/billing/workspace-team-renewal/"

    def test_owner_can_stop_future_team_renewal_from_a_sibling_project(self):
        BillingRecord.objects.create(
            subscription=self.last, provider="direct", external_id="test-pending-team",
            plan_code="team", amount_minor=9900, currency="GHS", status="pending",
            occurred_at=self.now,
        )
        BillingRecord.objects.create(
            subscription=self.free, provider="direct", external_id="pending-on-free",
            plan_code="team", amount_minor=9900, currency="GHS", status="unverified",
            occurred_at=self.now,
        )
        before = workspace_team_change(self.account.pk)
        self.assertTrue(before["renewal_configured"])
        self.assertEqual(before["paid_until"], self.last.current_period_end)
        self.assertEqual(before["next_plan"], "flex")
        response = self.client.delete(self.url(self.flex))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["renewal_configured"])
        self.assertTrue(response.data["active"])
        self.assertTrue(response.data["payment_pending"])
        self.assertEqual(response.data["paid_until"], self.last.current_period_end)
        self.assertEqual(response.data["next_plan"], "flex")
        for row in (self.first, self.last, self.flex, self.free, self.foreign):
            row.refresh_from_db()
        self.assertEqual(self.first.metadata, {})
        self.assertEqual(self.last.metadata, {})
        self.assertEqual(self.last.current_period_end, before["paid_until"])
        self.assertEqual(self.flex.metadata, {"flex_credits": 120})
        self.assertEqual(self.free.metadata, {})
        self.assertEqual(self.free.plan_code, "free")
        pending = BillingRecord.objects.get(external_id="pending-on-free")
        self.assertEqual(pending.status, "unverified")
        self.assertEqual(self.foreign.metadata, {"renewal_token": "other"})
        self.assertEqual(
            BillingRecord.objects.get(external_id="test-pending-team").status, "pending"
        )
        self.assertEqual(self.client.delete(self.url(self.flex)).status_code, 200)

    def test_no_cross_workspace_or_viewer_cancellation(self):
        self.assertEqual(self.client.delete(self.url(self.foreign)).status_code, 404)
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.client.delete(self.url(self.first)).status_code, 404)
        self.first.refresh_from_db()
        self.assertEqual(self.first.metadata, {"renewal_token": "test"})

    def test_no_free_date_for_team_without_fixed_expiration(self):
        self.last.current_period_end = None
        self.last.save(update_fields=["current_period_end"])
        self.assertIsNone(workspace_team_change(self.account.pk)["paid_until"])
