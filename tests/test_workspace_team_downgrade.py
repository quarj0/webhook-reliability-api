from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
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
from tests.enterprise_fixtures import enterprise_contract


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

    @override_settings(DASHBOARD_OPTIONAL_MFA=True)
    def test_existing_renewal_delete_supports_named_control_and_deferred_dashboard(self):
        # Existing route accepts an explicitly managed MFA control token,
        # not just the dashboard-specific token family.
        _, raw = ControlToken.issue(
            user=self.owner, name="Managed integration", mfa_verified=True,
            expires_at=self.now + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(self.client.delete(self.url(self.last)).status_code, 200)
        self.last.metadata = {"renewal_token": "fixture-second"}
        self.last.save(update_fields=["metadata"])
        UserMFA.objects.filter(user=self.owner).update(
            confirmed_at=None, enrollment_deferred=True,
        )
        _, raw = ControlToken.issue(
            user=self.owner, name="Dashboard session", dashboard_without_mfa=True,
            expires_at=self.now + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(self.client.delete(self.url(self.last)).status_code, 200)
        self.last.refresh_from_db()
        self.assertEqual(self.last.metadata, {})

    def downgrade_url(self, subscription):
        return f"/control/v2/projects/{subscription.project_id}/billing/workspace-downgrade/"

    def confirmation(self, expected=None):
        return {
            "target_plan": "free",
            "expected_paid_until": (expected or self.last.current_period_end).isoformat(),
            "confirm": True,
        }

    def test_custom_expiry_respects_underlying_team_then_flex(self):
        contract = enterprise_contract(self.account)
        status = workspace_downgrade_state(self.account.pk)
        self.assertEqual(status["state"], "contract_managed")
        self.assertEqual(status["paid_until"], contract.valid_until)
        with patch("django.utils.timezone.now", return_value=contract.valid_until):
            status = workspace_downgrade_state(self.account.pk)
            self.assertEqual(status["current_plan"], "team")
            self.assertEqual(status["state"], "retain_flex")
        with patch("django.utils.timezone.now", return_value=self.last.current_period_end):
            self.assertEqual(workspace_downgrade_state(self.account.pk)["current_plan"], "flex")
        self.flex.refresh_from_db()
        self.assertEqual(self.flex.metadata["flex_credits"], 120)

    def test_custom_expiry_does_not_create_a_team_subscription(self):
        self.first.delete()
        self.last.delete()
        self.flex.delete()
        contract = enterprise_contract(self.account)
        with patch("django.utils.timezone.now", return_value=contract.valid_until):
            self.assertEqual(workspace_downgrade_state(self.account.pk)["current_plan"], "free")

    def test_dormant_credits_on_team_require_reconciliation(self):
        self.flex.delete()
        self.last.metadata = {"flex_credits": 120, "renewal_token": "test"}
        self.last.save(update_fields=["metadata"])
        before = workspace_downgrade_state(self.account.pk)
        self.assertEqual(before["state"], "flex_reconciliation_required")
        with patch("django.utils.timezone.now", return_value=self.last.current_period_end):
            after = workspace_downgrade_state(self.account.pk)
            self.assertEqual(after["state"], "flex_reconciliation_required")
        self.last.refresh_from_db()
        self.assertEqual(self.last.metadata["flex_credits"], 120)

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


class WorkspaceDowngradeConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Billing", slug="billing-race")
        self.project = Project.objects.create(account=self.workspace, name="P", slug="p")
        self.owner = get_user_model().objects.create_user(username="downgrade-race-owner")
        self.member = AccountMembership.objects.create(
            account=self.workspace, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        now = timezone.now()
        UserMFA.objects.create(user=self.owner, encrypted_secret="fixture", confirmed_at=now)
        _, self.raw = ControlToken.issue(
            user=self.owner, name="Dashboard session", mfa_verified=True,
            expires_at=now + timedelta(hours=1),
        )
        self.subscription = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team",
            current_period_end=now + timedelta(days=30),
            metadata={"renewal_token": "fixture"},
        )

    def assert_raced(self, mutate, expected_status):
        if connection.vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL concurrent workspace transactions")
        from apps.billing.workspace_downgrade import lock_workspace

        reached = Event()
        release = Event()
        path = f"/control/v2/projects/{self.project.pk}/billing/workspace-downgrade/"
        data = {
            "target_plan": "free", "confirm": True,
            "expected_paid_until": self.subscription.current_period_end.isoformat(),
        }

        def wait_before_lock(*args, **kwargs):
            reached.set()
            if not release.wait(10):
                raise AssertionError("Concurrent mutation did not complete")
            return lock_workspace(*args, **kwargs)

        def request():
            close_old_connections()
            try:
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.raw}")
                return client.post(path, data, format="json").status_code
            finally:
                close_old_connections()

        with (
            patch("apps.billing.workspace_downgrade.lock_workspace", side_effect=wait_before_lock),
            patch("apps.billing.control_api._paystack", side_effect=AssertionError("payment")),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            response = pool.submit(request)
            try:
                self.assertTrue(reached.wait(10))
                # A separate physical connection commits authoritative state
                # after request authentication but before its workspace lock.
                with transaction.atomic():
                    lock_workspace(self.workspace.pk, require_active=True)
                    mutate()
            finally:
                release.set()
            self.assertEqual(response.result(timeout=10), expected_status)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata, {"renewal_token": "fixture"})
        self.assertFalse(WorkspaceAuditEvent.objects.filter(account=self.workspace).exists())

    def test_concurrent_owner_demotion_blocks_downgrade(self):
        self.assert_raced(
            lambda: AccountMembership.objects.filter(pk=self.member.pk).update(role="viewer"), 404,
        )

    def test_concurrent_paid_end_movement_requires_new_confirmation(self):
        self.assert_raced(
            lambda: ProjectSubscription.objects.filter(pk=self.subscription.pk).update(
                current_period_end=self.subscription.current_period_end + timedelta(days=1),
            ), 409,
        )
