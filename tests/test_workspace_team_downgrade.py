from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceGoAllocation
from apps.billing.renewal import workspace_team_change
from apps.billing.workspace_downgrade import workspace_downgrade_state
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    ControlToken,
    ProjectSubscription,
    UserMFA,
    WorkspaceAuditEvent,
)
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
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="fixture-only", confirmed_at=self.now,
        )
        self.session, raw = ControlToken.issue(
            user=self.owner, name="Dashboard session",
            expires_at=self.now + timedelta(hours=1), mfa_verified=True,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")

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
        self.assertTrue(before["renewal_enabled"])
        self.assertTrue(before["renewal_consent_pending"])
        self.assertEqual(before["paid_until"], self.last.current_period_end)
        self.assertEqual(before["next_plan"], "flex")
        response = self.client.delete(self.url(self.flex))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["renewal_configured"])
        self.assertFalse(response.data["renewal_enabled"])
        self.assertFalse(response.data["renewal_consent_pending"])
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
        _, raw = ControlToken.issue(
            user=self.viewer, name="Dashboard session", expires_at=self.now + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(self.client.delete(self.url(self.first)).status_code, 404)
        self.first.refresh_from_db()
        self.assertEqual(self.first.metadata, {"renewal_token": "test"})

    def test_no_free_date_for_team_without_fixed_expiration(self):
        self.last.current_period_end = None
        self.last.save(update_fields=["current_period_end"])
        self.assertIsNone(workspace_team_change(self.account.pk)["paid_until"])

    def downgrade_url(self, subscription):
        return f"/control/v2/projects/{subscription.project_id}/billing/workspace-downgrade/"

    def confirmation(self, expected=None):
        return {
            "target_plan": "free",
            "expected_paid_until": (expected or self.last.current_period_end).isoformat(),
            "confirm": True,
        }

    def test_paid_flex_and_pending_payment_are_not_forfeited(self):
        self.assertEqual(workspace_downgrade_state(self.account.pk)["state"], "retain_flex")
        blocked = self.client.post(
            self.downgrade_url(self.last), self.confirmation(), format="json",
        )
        self.assertEqual(blocked.status_code, 409)
        self.flex.refresh_from_db()
        self.assertEqual(self.flex.metadata, {"flex_credits": 120})
        self.flex.delete()  # Isolate a synthetic Team-only workspace for this case.
        BillingRecord.objects.create(
            subscription=self.last, provider="direct", external_id="pending-downgrade-team",
            plan_code="team", amount_minor=9900, currency="GHS", status="pending",
            occurred_at=self.now,
        )
        blocked = self.client.post(
            self.downgrade_url(self.last), self.confirmation(), format="json",
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.data["workspace_downgrade"]["state"], "payment_pending")
        self.last.refresh_from_db()
        self.assertEqual(self.last.metadata, {"renewal_reference": "test"})

    def test_exact_confirm_is_idempotent_and_preserves_paid_state_and_history(self):
        self.flex.delete()  # Isolate a synthetic Team-only workspace for this case.
        # Actual active Team state is preserved while renewal is disabled.
        next_month = (
            self.now.astimezone(UTC).date().replace(day=1) + timedelta(days=32)
        ).replace(day=1)
        end = datetime.combine(next_month, datetime.min.time(), UTC) + timedelta(
            days=26, hours=18, minutes=56, seconds=23,
        )
        self.last.current_period_end = end
        self.last.save(update_fields=["current_period_end"])
        self.last.project.django_admission_epoch = self.last.id
        self.last.project.save(update_fields=["django_admission_epoch"])
        record = BillingRecord.objects.create(
            subscription=self.last, provider="direct", external_id="paid-downgrade-team",
            plan_code="team", amount_minor=9900, currency="GHS", status="succeeded",
            occurred_at=self.now,
        )
        before = workspace_downgrade_state(self.account.pk)
        self.assertEqual(before["state"], "available")
        expected_month = (next_month + timedelta(days=32)).replace(day=1)
        self.assertEqual(
            before["possible_go_wait_until"],
            datetime.combine(expected_month, datetime.min.time(), UTC),
        )
        stale = self.client.post(
            self.downgrade_url(self.last), self.confirmation(end + timedelta(days=1)),
            format="json",
        )
        self.assertEqual(stale.status_code, 409)
        invalid = self.client.post(
            self.downgrade_url(self.last), {**self.confirmation(), "confirm": False},
            format="json",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(
            self.client.post(
                self.downgrade_url(self.foreign), self.confirmation(), format="json",
            ).status_code,
            404,
        )
        for _ in range(2):
            with patch("apps.billing.control_api._paystack", side_effect=AssertionError("payment")):
                response = self.client.post(
                    self.downgrade_url(self.last), self.confirmation(), format="json",
                )
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.data["workspace_downgrade"]["state"], "nonrenewing")
            self.assertEqual(response.data["workspace_downgrade"]["paid_until"], end)
        self.last.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual((self.last.plan_code, self.last.current_period_end), ("team", end))
        self.assertEqual(self.last.metadata, {})
        self.assertEqual(record.status, "succeeded")
        self.assertTrue(self.last.project.is_active)
        self.assertEqual(WorkspaceAuditEvent.objects.filter(
            account=self.account, action="workspace_team_nonrenewal",
        ).count(), 1)
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.metadata, {"renewal_token": "other"})

    def test_revocation_after_authentication_fails_before_cancellation(self):
        self.flex.delete()  # Isolate a synthetic Team-only workspace for this case.
        from apps.billing.workspace_downgrade import lock_workspace

        def revoke_then_lock(*args, **kwargs):
            # Simulate the exact request-to-transaction race. The locked
            # source token is no longer usable even though auth succeeded.
            ControlToken.objects.filter(pk=self.session.pk).update(is_active=False)
            return lock_workspace(*args, **kwargs)

        with patch("apps.billing.workspace_downgrade.lock_workspace", side_effect=revoke_then_lock):
            response = self.client.post(
                self.downgrade_url(self.last), self.confirmation(), format="json",
            )
        self.assertEqual(response.status_code, 403)
        self.last.refresh_from_db()
        self.assertEqual(self.last.metadata, {"renewal_reference": "test"})

    def test_expired_same_month_bound_team_is_not_reported_as_ready_free(self):
        self.flex.delete()  # Isolate a synthetic Team-only workspace for this case.
        for team in (self.first, self.last):
            team.current_period_end = self.now - timedelta(seconds=1)
            team.metadata = {}
            team.save(update_fields=["current_period_end", "metadata"])
        WorkspaceGoAllocation.objects.create(
            workspace=self.account, subscription=self.last, source="team",
            target_id=self.last.id, epoch=1, month=self.now.date().replace(day=1),
            expires_at=self.last.current_period_end, units=100, consumed=42,
            project_ids=[str(self.last.project_id)],
        )
        result = workspace_downgrade_state(self.account.pk)
        self.assertEqual(result["state"], "reconciliation_pending")
        self.assertEqual(result["current_plan"], "free")
        self.assertGreater(result["possible_go_wait_until"], self.now)
