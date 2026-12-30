from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIClient

from apps.billing.workspace_entitlements import can_add_project, workspace_project_allowance
from apps.controlplane.models import ProjectSubscription
from apps.projects.creation import create_project
from apps.security.passwordless import accept_invitation, send_invitation
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Account, APIKey, DeliveryAttempt, Endpoint, Event, Project
from apps.webhooks.usage import EventCreditsExhausted, EventQuotaExceeded, consume_event_quota
from tests.project_fixtures import grant_test_team


def project_for(account, name):
    return create_project(account_id=account.pk, name=name, slug=name)


class WorkspaceEntitlementTests(TestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Workspace", slug="workspace")
        self.project = project_for(self.workspace, "primary")

    def test_contract_slots_are_scoped_and_do_not_mint_event_credits(self):
        from django.core.management.base import CommandError

        now = timezone.now()
        args = [
            "record_enterprise_contract", str(self.workspace.pk),
            "--approve-reference", "test-terms", "--valid-from", now.isoformat(),
            "--valid-until", (now + timedelta(days=30)).isoformat(),
        ]
        for invalid in (9, 51):
            with self.assertRaises(CommandError):
                call_command(*args, "--project-limit", str(invalid))
        consume_event_quota(self.project, quantity=3)
        before = usage_snapshot(self.project)["events_remaining"]
        call_command(*args, "--project-limit", "10")
        self.assertEqual(workspace_project_allowance(self.workspace.pk).remaining, 9)
        testing = workspace_project_allowance(self.workspace.pk, environment="testing")
        self.assertEqual(testing.limit, 1)
        for index in range(9):
            sibling = project_for(self.workspace, f"extra-{index}")
        self.assertEqual(usage_snapshot(sibling)["events_remaining"], before)
        with self.assertRaises(PermissionDenied) as denied:
            project_for(self.workspace, "above-cap")
        self.assertEqual(denied.exception.detail["code"], "WORKSPACE_PROJECT_LIMIT")
        call_command("record_enterprise_contract", str(self.workspace.pk),
                     "--revoke-reference", "test-terms")
        allowance = workspace_project_allowance(self.workspace.pk)
        self.assertEqual((allowance.active, allowance.limit), (10, 1))
        self.assertFalse(allowance.can_create)

    def test_free_limit_survives_replacing_project_and_counts_legacy_projects(self):
        legacy = Project.objects.create(account=self.workspace, name="Legacy", slug="legacy")
        consume_event_quota(legacy, quantity=300)
        consume_event_quota(self.project, quantity=settings.CONTROL_DEFAULT_EVENT_QUOTA - 300)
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

    def test_existing_dated_team_pass_retains_calendar_month_reset(self):
        from datetime import UTC, datetime

        start = datetime(2026, 11, 29, 12, tzinfo=UTC)
        grant_test_team(self.workspace, self.project)
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
        ProjectSubscription.objects.filter(project=self.project).update(
            current_period_end=start + timedelta(days=30), metadata={},
        )
        with patch("django.utils.timezone.now", return_value=start):
            consume_event_quota(self.project, quantity=3)
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
            self.assertEqual(usage_snapshot(self.project)["allowance_window"], "calendar_month")
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=2)):
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 3)
            consume_event_quota(self.project)
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 2)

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
            ("custom", "free", 100), ("custom-expired", "free", 121),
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
            if name.startswith("custom"):
                from apps.billing.models import WorkspaceEnterpriseContract

                WorkspaceEnterpriseContract.objects.create(
                    workspace=account, reference=name, valid_from=now,
                    valid_until=now + timedelta(days=30), retention_days=120,
                )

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
            remaining, {events["flex"].pk, events["team"].pk, events["custom"].pk,
                        recent_failure.pk, pending.pk},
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


@override_settings(HOOKSTRIDE_TEAM_ACTIVE_PROJECT_LIMIT=3, HOOKSTRIDE_FLEX_ACTIVE_PROJECT_LIMIT=2)
class ActiveProjectLimitTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Limited", slug="limited")
        self.first = project_for(self.account, "first")

    def test_team_limit_is_workspace_wide_and_not_multiplied_by_purchases(self):
        grant_test_team(self.account, self.first)
        second = project_for(self.account, "second")
        grant_test_team(self.account, second)
        third = project_for(self.account, "third")
        self.assertEqual(workspace_project_allowance(self.account.pk).as_dict(), {
            "plan": "team", "active_projects": 3,
            "active_project_limit": 3, "remaining_project_slots": 0,
        })
        self.assertFalse(can_add_project(self.account.pk))
        with self.assertRaises(PermissionDenied) as caught:
            project_for(self.account, "fourth")
        self.assertEqual(caught.exception.detail["code"], "WORKSPACE_PROJECT_LIMIT")
        self.assertEqual(Project.objects.filter(account=self.account).count(), 3)
        self.assertFalse(ProjectSubscription.objects.filter(
            project__slug="fourth", project__account=self.account,
        ).exists())
        # Removing an active resource frees one slot, without deleting history.
        Project.objects.filter(pk=third.pk).update(is_active=False)
        self.assertTrue(can_add_project(self.account.pk))
        project_for(self.account, "replacement")
        self.assertFalse(can_add_project(self.account.pk))

    def test_flex_and_team_precedence_and_downgrade_do_not_deactivate_existing_projects(self):
        grant_test_team(self.account, self.first)
        ProjectSubscription.objects.filter(project=self.first).update(
            plan_code="flex", metadata={"flex_credits": 1},
        )
        second = project_for(self.account, "second")
        self.assertFalse(can_add_project(self.account.pk))
        grant_test_team(self.account, second)
        self.assertEqual(workspace_project_allowance(self.account.pk).limit, 3)
        third = project_for(self.account, "third")
        ProjectSubscription.objects.filter(project__account=self.account).update(status="past_due")
        allowance = workspace_project_allowance(self.account.pk)
        self.assertEqual(
            (allowance.plan, allowance.active, allowance.limit, allowance.remaining),
            ("free", 3, 1, 0),
        )
        self.assertTrue(Project.objects.get(pk=third.pk).is_active)
        with self.assertRaises(PermissionDenied) as caught:
            project_for(self.account, "blocked")
        self.assertEqual(caught.exception.detail["code"], "FREE_PROJECT_LIMIT")

    def test_exhausted_flex_blocks_additional_projects_but_keeps_existing_active(self):
        grant_test_team(self.account, self.first)
        ProjectSubscription.objects.filter(project=self.first).update(
            plan_code="flex", metadata={"flex_credits": 1},
        )
        second = project_for(self.account, "second")
        ProjectSubscription.objects.filter(project=self.first).update(
            metadata={"flex_credits": 0},
        )
        allowance = workspace_project_allowance(self.account.pk)
        self.assertEqual((allowance.plan, allowance.limit, allowance.remaining), ("flex", 1, 0))
        self.assertFalse(allowance.can_create)
        self.assertFalse(can_add_project(self.account.pk))
        with self.assertRaises(PermissionDenied):
            project_for(self.account, "blocked")
        self.assertTrue(Project.objects.get(pk=second.pk).is_active)
        ProjectSubscription.objects.filter(project=self.first).update(
            metadata={"flex_credits": 1},
        )
        Project.objects.filter(pk=second.pk).update(is_active=False)
        self.assertTrue(can_add_project(self.account.pk))
        project_for(self.account, "replacement")

    def test_other_workspace_has_independent_slots(self):
        grant_test_team(self.account, self.first)
        project_for(self.account, "second")
        project_for(self.account, "third")
        other = Account.objects.create(name="Other", slug="other-limited")
        self.assertTrue(can_add_project(other.pk))
        project_for(other, "independent")
        self.assertEqual(workspace_project_allowance(other.pk).active, 1)

    def test_membership_reports_same_allowance_without_granting_viewer_creation(self):
        from apps.controlplane.models import AccountMembership
        from apps.controlplane.serializers import AccountMembershipSerializer

        user = get_user_model().objects.create_user(
            username="slot-viewer", email="slot-viewer@example.test",
        )
        membership = AccountMembership.objects.create(
            account=self.account, user=user, role=AccountMembership.Role.VIEWER,
        )
        grant_test_team(self.account, self.first)
        data = AccountMembershipSerializer(membership).data
        self.assertFalse(data["can_create_project"])
        self.assertEqual(data["project_allowance"], {
            "plan": "team", "active_projects": 1,
            "active_project_limit": 3, "remaining_project_slots": 2,
        })


class CanonicalActiveProjectLimitTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Canonical", slug="canonical-plan")
        self.first = project_for(self.account, "first")

    def test_paid_project_allowance_uses_builtin_plan_limit(self):
        grant_test_team(self.account, self.first)
        for i in range(5):
            project_for(self.account, f"extra-{i}")
        allowance = workspace_project_allowance(self.account.pk)
        self.assertEqual(allowance.limit, 10)
        self.assertEqual(allowance.remaining, 4)
        self.assertTrue(allowance.can_create)
        for i in range(5, 9):
            project_for(self.account, f"extra-{i}")
        self.assertFalse(can_add_project(self.account.pk))


@override_settings(HOOKSTRIDE_TEAM_ACTIVE_PROJECT_LIMIT=2)
class ActiveProjectLimitConcurrencyTests(TransactionTestCase):
    def test_concurrent_creations_cannot_oversubscribe_last_slot(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row-lock verification requires PostgreSQL.")
        account = Account.objects.create(name="Race slots", slug="race-slots")
        first = project_for(account, "first")
        grant_test_team(account, first)
        barrier = Barrier(2)

        def create(name):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                project_for(account, name)
                return "created"
            except PermissionDenied as exc:
                return str(exc.detail["code"])
            finally:
                close_old_connections()

        with ThreadPoolExecutor(2) as workers:
            outcomes = list(workers.map(create, ["second-a", "second-b"]))
        self.assertCountEqual(outcomes, ["created", "WORKSPACE_PROJECT_LIMIT"])
        self.assertEqual(Project.objects.filter(account=account, is_active=True).count(), 2)
        self.assertEqual(ProjectSubscription.objects.filter(project__account=account).count(), 2)
