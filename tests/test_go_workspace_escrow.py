import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import skipUnless
from unittest.mock import MagicMock, patch
from uuid import uuid4

import psycopg
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections, connection
from django.test import TransactionTestCase
from django.utils import timezone
from psycopg import DatabaseError
from rest_framework.test import APIClient

from apps.billing import go_escrow
from apps.billing.go_escrow import (
    GoEscrowConflict,
    extend_flex_allowance,
    prepare_managed_inbound_project,
    provision,
    reconcile_commissioned_usage,
    reconcile_open_usage,
    renew_workspace_allowance,
    reserve,
    reserve_remaining_free,
    reserve_remaining_paid,
    seal_and_reconcile,
)
from apps.billing.go_escrow_balances import request_refund_seal
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.go_paid_pending_publisher import (
    prepare_paid_workspace,
    publish_inactive_paid_project_shells,
)
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.events.django_admission import AdmissionFreezeConflict, freeze_workspace_admission
from apps.events.legacy_receipts import stage_legacy_outbound_receipts
from apps.webhooks.acceptance_receipts import payload_digest
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import AcceptanceReceipt, Account, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.usage import EventCreditsExhausted, EventQuotaExceeded, consume_event_quota


class WorkspaceEscrowCase(TransactionTestCase):
    def setUp(self):
        self.owner = Account.objects.create(name="Workspace", slug="workspace")
        self.project = self.make_project(self.owner, "primary")
        self.sibling = self.make_project(self.owner, "sibling")
        self.foreign = self.make_project(
            Account.objects.create(name="Foreign", slug="foreign"), "other",
        )
        self.subscription = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="flex",
            metadata={"flex_credits": 10},
        )
        now = timezone.now().astimezone(UTC)
        self.expires_at = min(
            now + timedelta(hours=1),
            datetime.combine(go_escrow._next_month(now), datetime.min.time(), UTC),
        )

    def make_project(self, account, name):
        return Project.objects.create(
            account=account, name=name, slug=name, monthly_event_quota=10,
        )

    def reserve(self, *, units=7, allocation_id=None, workspace_id=None):
        return reserve(
            workspace_id=workspace_id or self.owner.pk, allocation_id=allocation_id or uuid4(),
            subscription_id=self.subscription.pk, units=units, expires_at=self.expires_at,
        )



class WorkspaceEscrowTests(WorkspaceEscrowCase):
    def _commissioned_usage_fixture(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL source admission guards")
        pin = uuid4()
        grant = reserve_remaining_paid(workspace_id=self.owner.pk, target_id=pin)
        freeze_workspace_admission(
            workspace_id=self.owner.pk, project_ids=grant.project_ids, epoch=grant.pk,
        )
        args = {
            "workspace_id": self.owner.pk, "allocation_id": grant.pk,
            "expected_target_id": pin, "handoff_epoch": grant.pk,
        }
        target = MagicMock()
        cursor = target.cursor.return_value.__enter__.return_value
        return grant, args, target, cursor

    def test_commissioned_flex_extension_reserves_once_and_requires_full_fence(self):
        grant, args, _, _ = self._commissioned_usage_fixture()
        self.subscription.metadata = {"flex_credits": 15}
        self.subscription.save(update_fields=["metadata"])
        for _ in range(2):
            result = go_escrow.reserve_commissioned_flex_extension(**args)
            self.assertEqual(result.units, 15)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 15)
        with self.assertRaises(AdmissionFreezeConflict):
            go_escrow.reserve_commissioned_flex_extension(**{
                **args, "handoff_epoch": uuid4(),
            })
        Project.objects.filter(pk=self.sibling.pk).update(is_active=False)
        self.subscription.metadata = {"flex_credits": 20}
        self.subscription.save(update_fields=["metadata"])
        with self.assertRaises(GoEscrowConflict):
            go_escrow.reserve_commissioned_flex_extension(**args)
        grant.refresh_from_db()
        self.assertEqual(grant.units, 15)

    def test_commissioned_renewal_requires_settled_prior_fenced_scope(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL source admission guards")
        now = timezone.now().astimezone(UTC)
        month = now.date().replace(day=1)
        prior_month = (month - timedelta(days=1)).replace(day=1)
        pin = uuid4()
        previous = WorkspaceGoAllocation.objects.create(
            workspace=self.owner, subscription=self.subscription, source="flex",
            target_id=pin, epoch=1, month=prior_month, units=7,
            expires_at=datetime.combine(month, datetime.min.time(), UTC),
            project_ids=[str(self.project.pk), str(self.sibling.pk)],
        )
        freeze_workspace_admission(
            workspace_id=self.owner.pk, project_ids=previous.project_ids, epoch=previous.pk,
        )
        args = {
            "workspace_id": self.owner.pk, "target_id": pin,
            "commissioned_binding": (previous.pk, previous.pk),
        }
        with self.assertRaisesRegex(GoEscrowConflict, "settled prior"):
            reserve_remaining_paid(**args)
        previous.consumed = 0
        previous.save(update_fields=["consumed"])
        with self.assertRaises(AdmissionFreezeConflict):
            reserve_remaining_paid(**{**args, "commissioned_binding": (previous.pk, uuid4())})
        renewed = reserve_remaining_paid(**args)
        self.assertEqual(renewed.epoch, 2)
        self.assertEqual(renewed.units, 10)
        self.assertEqual(renewed.month, month)
        self.assertEqual(reserve_remaining_paid(**args).pk, renewed.pk)

    def test_commissioned_usage_observes_then_settles_exactly_once(self):
        grant, args, target, cursor = self._commissioned_usage_fixture()
        usage = {str(self.project.pk): 2, str(self.sibling.pk): 1}
        cursor.fetchone.side_effect = [(3, usage, timezone.now(), None), None]
        with patch.object(go_escrow, "_target_identity", return_value=grant.target_id):
            observed = reconcile_commissioned_usage(target, **args)
            self.assertEqual(observed.observed_consumed, 3)
            self.assertIsNone(observed.consumed)
            self.subscription.refresh_from_db()
            self.assertEqual(self.subscription.metadata["flex_credits"], 10)
            self.assertEqual(UsageMonthly.objects.get(project=self.project).go_events_ingested, 2)
            self.assertIn(
                "snapshot_commissioned_workspace_grant", cursor.execute.call_args.args[0],
            )
            self.assertEqual(cursor.execute.call_args.args[1], (
                self.owner.pk, grant.pk, grant.target_id, grant.pk, False,
            ))

            # Simulate an expired source reservation and the committed Go seal.
            grant.expires_at = timezone.now() - timedelta(seconds=1)
            grant.save(update_fields=["expires_at"])
            sealed_at = timezone.now()
            cursor.fetchone.side_effect = [(3, usage, sealed_at, sealed_at), None]
            with (
                patch.object(go_escrow, "_settle", side_effect=RuntimeError("source unavailable")),
                self.assertRaisesRegex(RuntimeError, "source unavailable"),
            ):
                reconcile_commissioned_usage(target, **args, seal_expired=True)
            grant.refresh_from_db()
            self.assertIsNone(grant.consumed)
            self.subscription.refresh_from_db()
            self.assertEqual(self.subscription.metadata["flex_credits"], 10)

            # The same committed seal can safely be read and settled again.
            cursor.fetchone.side_effect = [(3, usage, sealed_at, sealed_at), None]
            settled = reconcile_commissioned_usage(target, **args, seal_expired=True)
            self.assertEqual(settled.consumed, 3)
            self.assertIsNone(settled.observed_consumed)
            self.subscription.refresh_from_db()
            self.assertEqual(self.subscription.metadata["flex_credits"], 7)
            target.cursor.reset_mock()
            retry = reconcile_commissioned_usage(target, **args, seal_expired=True)
            self.assertEqual(retry.consumed, 3)
            target.cursor.assert_not_called()
            self.subscription.refresh_from_db()
            self.assertEqual(self.subscription.metadata["flex_credits"], 7)

    def test_commissioned_usage_rejects_source_reservation_race(self):
        grant, args, target, cursor = self._commissioned_usage_fixture()
        cursor.fetchone.side_effect = [(2, {str(self.project.pk): 2}, timezone.now(), None), None]

        def change_reservation(*_):
            WorkspaceGoAllocation.objects.filter(pk=grant.pk).update(units=grant.units + 1)

        target.transaction.return_value.__exit__.side_effect = change_reservation
        with (
            patch.object(go_escrow, "_target_identity", return_value=grant.target_id),
            self.assertRaisesRegex(GoEscrowConflict, "source reservation changed"),
        ):
            reconcile_commissioned_usage(target, **args)
        grant.refresh_from_db()
        self.assertIsNone(grant.observed_consumed)
        self.assertIsNone(grant.consumed)
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project, go_events_ingested__gt=0,
        ).exists())

    def test_commissioned_usage_rejects_source_scope_race(self):
        grant, args, target, cursor = self._commissioned_usage_fixture()
        cursor.fetchone.side_effect = [(2, {str(self.project.pk): 2}, timezone.now(), None), None]

        def change_scope(*_):
            Project.objects.filter(pk=self.sibling.pk).update(is_active=False)

        target.transaction.return_value.__exit__.side_effect = change_scope
        with (
            patch.object(go_escrow, "_target_identity", return_value=grant.target_id),
            self.assertRaisesRegex(AdmissionFreezeConflict, "Active project scope changed"),
        ):
            reconcile_commissioned_usage(target, **args)
        grant.refresh_from_db()
        self.assertIsNone(grant.observed_consumed)
        self.assertIsNone(grant.consumed)
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project, go_events_ingested__gt=0,
        ).exists())

    def test_commissioned_usage_rejects_foreign_snapshot_and_live_seal(self):
        grant, args, target, cursor = self._commissioned_usage_fixture()
        now = timezone.now()
        with patch.object(go_escrow, "_target_identity", return_value=grant.target_id):
            for row, seal in (
                ((2, {str(self.foreign.pk): 2}, now, None), False),
                ((2, {str(self.project.pk): 2}, now, now), True),
                ((2, {str(self.project.pk): 1}, now, None), False),
            ):
                cursor.fetchone.side_effect = [row, None]
                with self.assertRaisesRegex(GoEscrowConflict, "snapshot is inconsistent"):
                    reconcile_commissioned_usage(target, **args, seal_expired=seal)
        grant.refresh_from_db()
        self.assertIsNone(grant.observed_consumed)
        self.assertIsNone(grant.consumed)
        self.assertFalse(UsageMonthly.objects.filter(
            project=self.project, go_events_ingested__gt=0,
        ).exists())

    def test_free_handoff_preserves_workspace_usage_and_holds_remaining_allowance(self):
        self.subscription.delete()
        consume_event_quota(self.sibling, quantity=3)
        self.sibling.is_active = False
        self.sibling.save(update_fields=["is_active"])
        target = uuid4()
        grant = reserve_remaining_free(workspace_id=self.owner.pk, target_id=target)
        self.assertEqual(grant.source, "free")
        self.assertIsNone(grant.subscription_id)
        self.assertEqual(grant.units, 7)
        self.assertEqual(grant.project_ids, [str(self.project.pk)])
        self.assertEqual(
            reserve_remaining_free(workspace_id=self.owner.pk, target_id=target).pk, grant.pk,
        )
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.project)
        go_escrow._settle(self.owner.pk, grant.pk, 2, {str(self.project.pk): 2})
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 5)
        consume_event_quota(self.project, quantity=5)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.project)

    def test_fleet_reserves_only_remaining_flex_and_reuses_same_target(self):
        consume_event_quota(self.sibling, quantity=3)
        target = uuid4()
        allocation = reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target)
        self.assertEqual(allocation.units, 7)
        self.assertEqual(allocation.target_id, target)
        self.assertEqual(set(allocation.project_ids), {str(self.project.pk), str(self.sibling.pk)})
        self.assertEqual(
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target).pk,
            allocation.pk,
        )
        with self.assertRaises(GoEscrowConflict):
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=uuid4())
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(self.project)
        self.assertFalse(Project.objects.filter(
            account=self.owner, django_admission_epoch__isnull=False,
        ).exists())

    def test_fleet_team_respects_current_period_and_previous_usage(self):
        self.subscription.plan_code = "team"
        self.subscription.current_period_end = self.expires_at
        self.subscription.metadata = {
            "team_period_start": (self.expires_at - timedelta(days=30)).isoformat(),
            "team_period_used": 4,
        }
        self.subscription.save()
        target = uuid4()
        grant = reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target)
        self.assertEqual(grant.units, 6)
        self.assertEqual(grant.expires_at, self.expires_at)
        self.assertEqual(
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target).pk, grant.pk,
        )
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.sibling)

    def test_fleet_refuses_mixed_sources_and_changed_scope(self):
        extra = ProjectSubscription.objects.create(
            project=self.sibling, provider="direct", plan_code="flex",
            metadata={"flex_credits": 50},
        )
        target = uuid4()
        with self.assertRaises(GoEscrowConflict):
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target)
        extra.delete()
        reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target)
        self.sibling.is_active = False
        self.sibling.save(update_fields=["is_active"])
        with self.assertRaises(GoEscrowConflict):
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=target)

    def test_fleet_refuses_existing_manual_reservation(self):
        self.reserve()
        with self.assertRaises(GoEscrowConflict):
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=uuid4())
    def test_fleet_refuses_exhaustion(self):
        self.subscription.metadata = {"flex_credits": 0}
        self.subscription.save(update_fields=["metadata"])
        with self.assertRaises(GoEscrowConflict):
            reserve_remaining_paid(workspace_id=self.owner.pk, target_id=uuid4())
        self.assertFalse(self.owner.workspacegoallocation_set.exists())

    def test_reservation_holds_shared_flex_balance_and_is_idempotent(self):
        allocation = self.reserve()
        self.assertEqual(
            self.reserve(allocation_id=allocation.pk).pk, allocation.pk,
        )
        self.assertEqual(set(allocation.project_ids), {str(self.project.pk), str(self.sibling.pk)})
        with self.assertRaises(GoEscrowConflict):
            self.reserve(units=6, allocation_id=allocation.pk)
        with self.assertRaises(GoEscrowConflict):
            self.reserve(workspace_id=self.foreign.account_id)
        consume_event_quota(self.sibling, quantity=3)
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(self.project)
        self.assertEqual(usage_snapshot(self.project)["flex_credits_remaining"], 0)
        consume_event_quota(self.foreign)

    def test_team_reservation_is_fenced_by_prepaid_period(self):
        self.subscription.plan_code = "team"
        self.subscription.current_period_end = self.expires_at - timedelta(seconds=2)
        self.subscription.metadata = {
            "team_period_start": (
                self.subscription.current_period_end - timedelta(days=30)
            ).isoformat(),
            "team_period_used": 1,
        }
        self.subscription.save()

        with self.assertRaises(GoEscrowConflict):
            self.reserve()
        self.expires_at -= timedelta(seconds=3)
        grant = self.reserve()
        consume_event_quota(self.sibling, quantity=2)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.project)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["used"], 3)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["remaining"], 0)
        go_escrow._publish_open_usage(
            self.owner.pk, grant.pk, 2, {str(self.project.pk): 2}, timezone.now(),
        )
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["used"], 5)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["remaining"], 0)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.project)
        go_escrow._settle(self.owner.pk, grant.pk, 2, {str(self.project.pk): 2})
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["used"], 5)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["remaining"], 5)

    def test_legacy_team_calendar_allowance_retains_old_go_reservation(self):
        self.subscription.plan_code = "team"
        self.subscription.current_period_end = self.expires_at + timedelta(days=1)
        start = self.subscription.current_period_end - timedelta(days=30)
        self.subscription.metadata = {"team_period_start": start.isoformat(), "team_period_used": 0}
        self.subscription.save()
        grant = self.reserve()
        # Simulate an allocation created by the earlier, unmarked-pass reserve path.
        self.subscription.metadata = {}
        self.subscription.save(update_fields=["metadata"])
        self.assertEqual(usage_snapshot(self.project)["allowance_window"], "calendar_month")
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 3)
        consume_event_quota(self.sibling, quantity=3)
        with self.assertRaises(EventQuotaExceeded):
            consume_event_quota(self.project)
        go_escrow._publish_open_usage(
            self.owner.pk, grant.pk, 2, {str(self.project.pk): 2}, timezone.now(),
        )
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
        go_escrow._settle(self.owner.pk, grant.pk, 2, {str(self.project.pk): 2})
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 5)

    def test_django_intake_and_reservation_serialize_on_postgresql(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL workspace row locks")

        def attempt(operation):
            close_old_connections()
            try:
                operation()
                return True
            except (GoEscrowConflict, EventCreditsExhausted):
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            hold = pool.submit(attempt, self.reserve)
            accept = pool.submit(attempt, lambda: consume_event_quota(self.sibling, quantity=6))
            self.assertNotEqual(hold.result(timeout=10), accept.result(timeout=10))


@skipUnless(os.environ.get("HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"), "Requires disposable Go DB")
class GoWorkspaceEscrowIntegrationTests(WorkspaceEscrowCase):
    def setUp(self):
        super().setUp()
        self.target = psycopg.connect(os.environ["HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"])
        self.addCleanup(self.target.close)
        self.assertEqual(self.target.info.dbname, "hookstride_data_plane_test")
        self.assertEqual(self.target.info.host, "127.0.0.1")
        self.routes = {}
        with self.target.transaction():
            for project in (self.project, self.sibling, self.foreign):
                self.target.execute(
                    """INSERT INTO hookstride_data.projects (id, active, config_expires_at)
                       VALUES (%s, false, clock_timestamp() + interval '10 minutes')""",
                    (project.pk,),
                )

                endpoint = uuid4()
                credential = hashlib.sha256(uuid4().bytes).digest()
                self.target.execute(
                    "INSERT INTO hookstride_data.destinations (project_id, id) VALUES (%s, %s)",
                    (project.pk, endpoint),
                )
                self.target.execute(
                    "INSERT INTO hookstride_data.api_keys (project_id, digest) VALUES (%s, %s)",
                    (project.pk, credential),
                )
                self.routes[project.pk] = (credential, str(endpoint))

    def charge_go(self, project, units):
        digest, endpoint = self.routes[project.pk]
        with self.target.transaction():
            for _ in range(units):
                receipt_key = uuid4().hex
                result = self.target.execute(
                    """SELECT accepted_event FROM hookstride_data.accept_single_event(
                        %s, %s, %s, %s, 'fixture.escrow', '{}'::jsonb
                    )""",
                    (digest, endpoint, receipt_key, hashlib.sha256(receipt_key.encode()).digest()),
                ).fetchone()[0]
                self.assertIsNotNone(result)

    def test_free_to_team_preserves_go_history_without_spending_team_twice(self):
        self.subscription.delete()
        grant = reserve_remaining_free(
            workspace_id=self.owner.pk, target_id=go_escrow._target_identity(self.target),
        )
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active=true WHERE id=ANY(%s)",
                ([self.project.pk, self.sibling.pk],),
            )
        self.charge_go(self.project, 2)
        sub = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team",
            current_period_end=timezone.now() + timedelta(days=30),
            metadata={"team_period_start": timezone.now().isoformat(), "team_period_used": 0},
        )
        scope = [self.project.pk, self.sibling.pk]
        with (
            patch.object(go_escrow, "_publish_team_upgrade", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            go_escrow.upgrade_free_to_team(self.target, scope=scope, **args)
        grant.refresh_from_db()
        self.assertEqual((grant.pending_free_units, grant.units), (10, 12))
        for _ in range(2):
            current = go_escrow.upgrade_free_to_team(self.target, scope=scope, **args)
            self.assertEqual((current.units, current.free_consumed), (12, 2))
            self.assertEqual(current.subscription_id, sub.pk)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["used"], 0)
        self.charge_go(self.sibling, 1)
        reconcile_open_usage(self.target, **args)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["used"], 1)
        settled = seal_and_reconcile(self.target, **args)
        self.assertEqual(settled.consumed, 3)
        self.assertEqual(usage_snapshot(self.project)["team_periods"][0]["used"], 1)
        with self.assertRaises(GoEscrowConflict):
            go_escrow.upgrade_free_to_team(self.target, scope=scope, **args)

    def test_flex_topup_preserves_consumption_and_retries_after_target_failure(self):
        with self.target.transaction():
            identity = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
        grant = reserve_remaining_paid(workspace_id=self.owner.pk, target_id=identity)
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active=true WHERE id=ANY(%s)",
                ([self.project.pk, self.sibling.pk],),
            )
        self.charge_go(self.project, 2)
        self.subscription.metadata = {"flex_credits": 15}
        self.subscription.save(update_fields=["metadata"])
        with (
            patch.object(go_escrow, "_publish_flex_extension", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            extend_flex_allowance(self.target, **args)
        grant.refresh_from_db()
        self.assertEqual(grant.units, 15)
        with self.target.transaction():
            self.assertEqual(self.target.execute(
                """SELECT allocated, consumed FROM hookstride_data.workspace_intake_grants
                   WHERE allocation_id=%s""", (grant.pk,),
            ).fetchone(), (10, 2))
        for _ in range(2):
            self.assertEqual(extend_flex_allowance(self.target, **args).units, 15)
        self.charge_go(self.sibling, 13)
        with self.assertRaises(DatabaseError) as exhausted:
            self.charge_go(self.project, 1)
        self.assertEqual(exhausted.exception.sqlstate, "HS429")
        # A second interrupted top-up must not prevent a refund/expiry fence.
        self.subscription.metadata = {"flex_credits": 20}
        self.subscription.save(update_fields=["metadata"])
        with (
            patch.object(go_escrow, "_publish_flex_extension", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            extend_flex_allowance(self.target, **args)
        self.assertEqual(seal_and_reconcile(self.target, **args).consumed, 15)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 5)
        with self.assertRaises(GoEscrowConflict):
            extend_flex_allowance(self.target, **args)

    def test_current_flex_topup_drains_held_event_through_existing_escrow(self):
        from apps.billing.credit_hold_sweep import _process_one

        with self.target.transaction():
            if not self.target.execute(
                "SELECT to_regclass('hookstride_data.credit_holds') IS NOT NULL"
            ).fetchone()[0]:
                self.skipTest("Requires the current additive Go hold schema")
            identity = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
        grant = reserve_remaining_paid(workspace_id=self.owner.pk, target_id=identity)
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active=true WHERE id=ANY(%s)",
                ([self.project.pk, self.sibling.pk],),
            )
            self.target.execute(
                """UPDATE hookstride_data.credit_hold_runtime
                   SET admission_contract_version=1,
                       worker_until=clock_timestamp()+interval '3 minutes' WHERE singleton"""
            )
        self.charge_go(self.project, 10)
        endpoint = self.routes[self.sibling.pk][1]
        event_id = uuid4()
        with self.target.transaction():
            held, deadline = self.target.execute(
                """SELECT hold_id,deadline FROM hookstride_data.reserve_credit_hold(
                    %s,1,1,1,512,NULL)""", (self.sibling.pk,),
            ).fetchone()
            self.target.execute(
                """INSERT INTO hookstride_data.events
                   (id,project_id,destination_id,event_type,payload,status,credit_hold_id,
                    credit_hold_expires_at)
                   VALUES(%s,%s,%s,'fixture.hold','{}','held_for_credits',%s,%s)""",
                (event_id, self.sibling.pk, endpoint, held, deadline),
            )
        try:
            # A real Django Flex purchase extension, not a second ledger.
            self.subscription.metadata = {"flex_credits": 15}
            self.subscription.save(update_fields=["metadata"])
            self.assertEqual(extend_flex_allowance(self.target, **args).units, 15)
            _process_one(self.target, held)
            _process_one(self.target, held)  # durable duplicate is a no-op.
            with self.target.transaction():
                self.assertEqual(self.target.execute(
                    """SELECT allocated,consumed FROM hookstride_data.workspace_intake_grants
                       WHERE allocation_id=%s""", (grant.pk,),
                ).fetchone(), (15, 11))
                self.assertEqual(self.target.execute(
                    """SELECT status,(SELECT count(*) FROM hookstride_data.delivery_outbox
                       WHERE event_id=%s) FROM hookstride_data.events WHERE id=%s""",
                    (event_id, event_id),
                ).fetchone(), ("pending", 1))
        finally:
            with self.target.transaction():
                self.target.execute("DELETE FROM hookstride_data.credit_holds WHERE id=%s", (held,))
                self.target.execute(
                    "UPDATE hookstride_data.credit_hold_runtime "
                    "SET worker_until=NULL,admission_contract_version=0 WHERE singleton"
                )

    def test_expiry_notice_transfers_to_billing_outbox_once(self):
        from apps.billing.credit_hold_sweep import _transfer_notices
        from apps.billing.models import CreditHoldExpiryNotice

        with self.target.transaction():
            if not self.target.execute(
                "SELECT to_regclass('hookstride_data.credit_hold_expiry_notices') IS NOT NULL"
            ).fetchone()[0]:
                self.skipTest("Requires the current additive Go hold schema")
            identity = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
            bucket = self.target.execute("""
                INSERT INTO hookstride_data.credit_hold_expiry_notices
                  (workspace_id,bucket,expired_units,expired_routed_items)
                VALUES(%s,clock_timestamp()-interval '20 minutes',3,5)
                RETURNING bucket
            """, (self.owner.pk,)).fetchone()[0]
        # Production sync connections are autocommit and use independently
        # committed source/target writes with a stable uniqueness fence.
        self.target.autocommit = True
        try:
            _transfer_notices(self.target, identity)
            _transfer_notices(self.target, identity)
            notice = CreditHoldExpiryNotice.objects.get(
                workspace=self.owner, bucket=bucket, target_id=identity,
            )
            self.assertEqual((notice.expired_units, notice.expired_routed_items), (3, 5))
            self.assertIsNone(notice.sent_at)
        finally:
            self.target.execute(
                "DELETE FROM hookstride_data.credit_hold_expiry_notices WHERE workspace_id=%s",
                (self.owner.pk,),
            )
            self.target.autocommit = False

    def test_monthly_paid_renewal_settles_before_reserving_again(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires two disposable PostgreSQL databases")
        now = timezone.now().astimezone(UTC)
        month = now.date().replace(day=1)
        prior_month = (month - timedelta(days=1)).replace(day=1)
        expiry = datetime.combine(month, datetime.min.time(), UTC)
        project_ids = [self.project.pk, self.sibling.pk]
        with self.target.transaction():
            target_id = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
        previous = WorkspaceGoAllocation.objects.create(
            workspace=self.owner, subscription=self.subscription, source="flex",
            target_id=target_id, epoch=1, month=prior_month, expires_at=expiry,
            units=7, project_ids=[str(pk) for pk in project_ids],
        )
        with self.target.transaction():
            # Historical snapshot written before the grant was bound.
            self.target.execute(
                """INSERT INTO hookstride_data.monthly_usage (project_id,month,accepted)
                   VALUES (%s,%s,3)""", (self.project.pk, prior_month),
            )
            self.target.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id, month, allocated, consumed, expires_at,
                    allocation_id, allocation_epoch) VALUES (%s,%s,7,3,%s,%s,1)""",
                (self.owner.pk, prior_month, expiry, previous.pk),
            )
            for pk in project_ids:
                self.target.execute(
                    """INSERT INTO hookstride_data.workspace_intake_projects
                       (project_id,workspace_id) VALUES (%s,%s)""", (pk, self.owner.pk),
                )
                self.target.execute(
                    """INSERT INTO hookstride_data.workspace_intake_grant_projects
                       (allocation_id,project_id) VALUES (%s,%s)""", (previous.pk, pk),
                )
        args = {"workspace_id": self.owner.pk, "expected_target_id": target_id}
        grant = renew_workspace_allowance(self.target, **args)
        self.assertEqual(grant.units, 7)
        self.assertEqual(grant.epoch, 2)
        self.assertEqual(renew_workspace_allowance(self.target, **args).pk, grant.pk)
        previous.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(previous.consumed, 3)
        self.assertEqual(self.subscription.metadata["flex_credits"], 7)

    def test_legacy_receipts_are_staged_without_events_or_quota(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires two disposable PostgreSQL databases")
        with self.target.transaction():
            target_id = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
        scope = [self.project.pk, self.sibling.pk]
        epoch = uuid4()
        args = {
            "workspace_id": self.owner.pk, "project_ids": scope,
            "epoch": epoch, "expected_target_id": target_id,
        }
        endpoint = Endpoint.objects.create(
            project=self.project, name="History", url="https://receiver.example.test/hooks",
        )
        old = Event.objects.create(
            endpoint=endpoint, event_type="test.event", payload={}, idempotency_key="live",
        )
        expiry = timezone.now() + timedelta(days=2)
        AcceptanceReceipt.objects.create(
            project=self.project, destination_id=endpoint.pk,
            key_digest=hashlib.sha256(b"archived").hexdigest(),
            payload_digest=payload_digest("test.event", {}),
            event_id=uuid4(), event_type="test.event", status="delivered", expires_at=expiry,
        )
        with self.assertRaises(GoEscrowConflict):
            stage_legacy_outbound_receipts(self.target, **args)
        freeze_workspace_admission(workspace_id=self.owner.pk, project_ids=scope, epoch=epoch)
        with self.assertRaises(GoEscrowConflict):
            stage_legacy_outbound_receipts(self.target, **args)
        Event.objects.filter(pk=old.pk).update(status="delivered")
        for _ in range(2):
            stage_legacy_outbound_receipts(self.target, **args)
        with self.target.transaction():
            rows = self.target.execute(
                """SELECT scope, result, expires_at FROM hookstride_data.acceptance_receipts
                   WHERE project_id = %s ORDER BY scope""",
                (self.project.pk,),
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row[0].startswith("legacy:") for row in rows))
            self.assertIn(expiry, [row[2] for row in rows])
            self.assertEqual(self.target.execute(
                "SELECT count(*) FROM hookstride_data.events WHERE project_id = %s",
                (self.project.pk,),
            ).fetchone()[0], 0)
            self.assertEqual(self.target.execute(
                "SELECT count(*) FROM hookstride_data.monthly_usage WHERE project_id = %s",
                (self.project.pk,),
            ).fetchone()[0], 0)

    def test_workspace_commission_waits_for_drain_then_activates_and_refreshes(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires two disposable PostgreSQL databases")
        self.subscription.delete()
        consume_event_quota(self.project, quantity=3)
        endpoint = Endpoint.objects.create(
            project=self.project, name="Retired", url="https://receiver.example.test/hooks",
            is_active=False,
        )
        pending = Event.objects.create(endpoint=endpoint, event_type="test.event", payload={})
        scope = [self.project.pk, self.sibling.pk]
        with self.target.transaction():
            identity = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
            for table in ("api_keys", "destinations"):
                self.target.execute(
                    f"DELETE FROM hookstride_data.{table} WHERE project_id=ANY(%s)", (scope,),
                )
            self.target.execute("DELETE FROM hookstride_data.projects WHERE id=ANY(%s)", (scope,))
            for path in (
                "dataplane/paid_pending_publisher_draft.sql",
                "dataplane/delivery_claim_authority_draft.sql",
                "dataplane/delivery_retention_authority.sql",
            ):
                self.target.execute(Path(path).read_text())
            self.target.execute("CREATE ROLE fleet_worker_fixture LOGIN")
            self.target.execute("CREATE ROLE fleet_legacy_fixture LOGIN")
            self.target.execute("CREATE ROLE fleet_publisher_fixture LOGIN")
            self.target.execute(
                """GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid)
                   TO fleet_worker_fixture"""
            )
            self.target.execute(
                """INSERT INTO hookstride_data.compatible_delivery_logins
                   VALUES ('fleet_worker_fixture'::regrole::oid)"""
            )

        def remove_guards():
            with self.target.transaction():
                for table, trigger in (
                    ("recovery_notice_sequences", "recovery_notice_sequences_delivery_login"),
                    ("recovery_notices", "recovery_notices_delivery_login"),
                    ("destination_circuits", "circuits_delivery_login"),
                    ("destination_dispatch_limits", "dispatch_limits_delivery_login"),
                    ("destination_permits", "permits_delivery_login"),
                    ("destination_delivery", "destination_publisher_login"),
                    ("delivery_outbox", "outbox_delivery_claim_login"),
                    ("events", "event_delivery_login"),
                    ("delivery_attempts", "attempt_delivery_login"),
                    ("projects", "projects_delivery_authority_guard"),
                ):
                    self.target.execute(f"DROP TRIGGER {trigger} ON hookstride_data.{table}")
                self.target.execute(
                    """DROP FUNCTION hookstride_data.prune_commissioned_history(uuid);
                       DROP FUNCTION hookstride_data.check_delivery_claim_login();
                       DROP FUNCTION hookstride_data.check_delivery_authority_change();
                       DROP FUNCTION hookstride_data.commission_delivery_claim_login(
                           uuid, name, name, bigint);
                       DROP FUNCTION hookstride_data.prepare_paid_delivery_claim_login(
                           uuid, name, name, uuid, uuid, bigint, uuid);
                       DROP FUNCTION hookstride_data.commission_delivery_claim_login_internal(
                           uuid, name, name, bigint, uuid, uuid, bigint, uuid);
                       DROP TABLE hookstride_data.compatible_delivery_logins;
                       ALTER TABLE hookstride_data.projects
                           DROP CONSTRAINT projects_delivery_authority_scope,
                           DROP CONSTRAINT projects_paid_pending_inert,
                           DROP COLUMN delivery_authority_allocation_id,
                           DROP COLUMN delivery_authority_grant_epoch,
                           DROP COLUMN delivery_authority_handoff_epoch,
                           DROP COLUMN delivery_authority_login,
                           DROP COLUMN delivery_publisher_login,
                           DROP COLUMN delivery_authority_epoch,
                           DROP COLUMN paid_pending_allocation_id,
                           DROP COLUMN paid_pending_allocation_epoch;
                       DROP ROLE fleet_worker_fixture;
                       DROP ROLE fleet_legacy_fixture;
                       DROP ROLE fleet_publisher_fixture;"""
                )

        self.addCleanup(remove_guards)
        args = {
            "workspace_id": self.owner.pk, "expected_target_id": identity,
            "worker_login": "fleet_worker_fixture", "legacy_login": "fleet_legacy_fixture",
            "publisher_login": "fleet_publisher_fixture", "delivery_key": b"d" * 32,
            "inbound_key": b"i" * 32,
        }
        self.assertEqual(commission_workspace(self.target, **args), "draining")
        with self.target.transaction():
            self.assertEqual(self.target.execute(
                "SELECT count(*) FROM hookstride_data.projects WHERE id=ANY(%s) AND active",
                (scope,),
            ).fetchone()[0], 0)
        Event.objects.filter(pk=pending.pk).update(status=Event.Status.DELIVERED)
        self.assertEqual(commission_workspace(self.target, **args), "activated")
        self.assertEqual(commission_workspace(self.target, **args), "refreshed")
        grant = WorkspaceGoAllocation.objects.get(workspace=self.owner)
        self.assertEqual(grant.units, 7)
        with self.target.transaction():
            rows = self.target.execute(
                """SELECT active, delivery_authority_handoff_epoch,
                          delivery_authority_epoch, monthly_limit
                   FROM hookstride_data.projects WHERE id=ANY(%s)""",
                (scope,),
            ).fetchall()
        self.assertEqual(rows, [(True, grant.pk, 1, None)] * 2)
        self.assertEqual(Project.objects.filter(
            account=self.owner, django_admission_epoch=grant.pk,
        ).count(), 2)

        # A valid worker/publisher identity is insufficient if a target
        # binding points outside the Django workspace. Reject the entire
        # sweep before any quota or configuration publication.
        with self.target.transaction():
            before = self.target.execute(
                """SELECT id, config_generation FROM hookstride_data.projects
                   WHERE id=ANY(%s) ORDER BY id""", (scope,),
            ).fetchall()
            self.target.execute(
                """UPDATE hookstride_data.workspace_intake_projects SET workspace_id=%s
                   WHERE project_id=%s""", (self.foreign.account_id, self.sibling.pk),
            )
        try:
            with self.assertRaisesRegex(GoEscrowConflict, "workspace scope"):
                commission_workspace(self.target, **args, refresh_only=True)
        finally:
            with self.target.transaction():
                self.target.execute(
                    """UPDATE hookstride_data.workspace_intake_projects SET workspace_id=%s
                       WHERE project_id=%s""", (self.owner.pk, self.sibling.pk),
                )
        with self.target.transaction():
            self.target.execute(
                """UPDATE hookstride_data.projects
                   SET delivery_publisher_login='fleet_legacy_fixture'::regrole::oid
                   WHERE id=%s""", (self.sibling.pk,),
            )
        try:
            with self.assertRaisesRegex(GoEscrowConflict, "publisher authority"):
                commission_workspace(self.target, **args, refresh_only=True)
        finally:
            with self.target.transaction():
                self.target.execute(
                    """UPDATE hookstride_data.projects
                       SET delivery_publisher_login='fleet_publisher_fixture'::regrole::oid
                       WHERE id=%s""", (self.sibling.pk,),
                )
        with self.target.transaction():
            self.target.execute(
                """UPDATE hookstride_data.projects SET delivery_authority_allocation_id=%s
                   WHERE id=%s""", (uuid4(), self.sibling.pk),
            )
        try:
            with self.assertRaisesRegex(GoEscrowConflict, "workspace scope"):
                commission_workspace(self.target, **args, refresh_only=True)
        finally:
            with self.target.transaction():
                self.target.execute(
                    """UPDATE hookstride_data.projects SET delivery_authority_allocation_id=%s
                       WHERE id=%s""", (grant.pk, self.sibling.pk),
                )
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active=true WHERE id=%s",
                (self.foreign.pk,),
            )
            self.target.execute(
                """INSERT INTO hookstride_data.workspace_intake_projects
                   (project_id, workspace_id) VALUES (%s, %s)""",
                (self.foreign.pk, self.owner.pk),
            )
        try:
            with self.assertRaisesRegex(GoEscrowConflict, "explicit reconciliation"):
                commission_workspace(self.target, **args, refresh_only=True)
        finally:
            with self.target.transaction():
                self.target.execute(
                    "DELETE FROM hookstride_data.workspace_intake_projects WHERE project_id=%s",
                    (self.foreign.pk,),
                )
                self.target.execute(
                    "UPDATE hookstride_data.projects SET active=false WHERE id=%s",
                    (self.foreign.pk,),
                )
        with self.target.transaction():
            self.assertEqual(self.target.execute(
                """SELECT id, config_generation FROM hookstride_data.projects
                   WHERE id=ANY(%s) ORDER BY id""", (scope,),
            ).fetchall(), before)
        self.assertEqual(WorkspaceGoAllocation.objects.filter(workspace=self.owner).count(), 1)
        self.assertEqual(commission_workspace(self.target, **args, refresh_only=True), "refreshed")

    def test_automatic_paid_preparation_is_retryable_without_activation(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires two disposable PostgreSQL databases")
        with self.target.transaction():
            identity = self.target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
        scope = {"workspace_id": self.owner.pk, "expected_target_id": identity}
        with self.assertRaises(GoEscrowConflict):
            prepare_paid_workspace(self.target, **scope)
        self.assertFalse(self.owner.workspacegoallocation_set.exists())
        project_ids = [self.project.pk, self.sibling.pk]
        with self.target.transaction():
            self.target.execute(Path("dataplane/paid_pending_publisher_draft.sql").read_text())
            self.target.execute(
                "DELETE FROM hookstride_data.api_keys WHERE project_id = ANY(%s)", (project_ids,),
            )
            self.target.execute(
                "DELETE FROM hookstride_data.destinations WHERE project_id = ANY(%s)",
                (project_ids,),
            )
            self.target.execute(
                "DELETE FROM hookstride_data.projects WHERE id = ANY(%s)", (project_ids,),
            )

        def remove_guard():
            with self.target.transaction():
                self.target.execute(
                    """ALTER TABLE hookstride_data.projects
                       DROP CONSTRAINT projects_paid_pending_inert,
                       DROP COLUMN paid_pending_allocation_id,
                       DROP COLUMN paid_pending_allocation_epoch"""
                )

        self.addCleanup(remove_guard)
        with self.assertRaises(GoEscrowConflict):
            prepare_paid_workspace(self.target, **{**scope, "expected_target_id": uuid4()})
        self.assertFalse(self.owner.workspacegoallocation_set.exists())
        consume_event_quota(self.project, quantity=3)
        grant = prepare_paid_workspace(self.target, **scope)
        self.assertEqual(grant.units, 7)
        self.assertEqual(prepare_paid_workspace(self.target, **scope).pk, grant.pk)
        self.assertEqual(self.owner.workspacegoallocation_set.count(), 1)
        self.assertFalse(Project.objects.filter(
            account=self.owner, django_admission_epoch__isnull=False,
        ).exists())
        with self.target.transaction():
            rows = self.target.execute(
                """SELECT p.active, p.config_generation, a.prepared_allocation_id, g.consumed
                   FROM hookstride_data.projects p
                   JOIN hookstride_data.managed_inbound_authority a ON a.project_id = p.id
                   JOIN hookstride_data.workspace_intake_grants g
                     ON g.allocation_id = a.prepared_allocation_id
                   WHERE p.id = ANY(%s)""",
                (project_ids,),
            ).fetchall()
        self.assertEqual(rows, [(False, 0, grant.pk, 0)] * 2)

    def test_django_reservation_publishes_only_fenced_prepublisher_rows(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires two disposable PostgreSQL databases")
        grant = self.reserve()
        scope = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        publisher = publish_inactive_paid_project_shells
        with self.assertRaises(GoEscrowConflict):
            publisher(self.target, **scope)

        guard = Path("dataplane/paid_pending_publisher_draft.sql").read_text()
        project_ids = sorted((self.project.pk, self.sibling.pk))
        with self.target.transaction():
            self.target.execute(guard)

        def remove_guard():
            with self.target.transaction():
                self.target.execute(
                    """ALTER TABLE hookstride_data.projects
                       DROP CONSTRAINT projects_paid_pending_inert,
                       DROP COLUMN paid_pending_allocation_id,
                       DROP COLUMN paid_pending_allocation_epoch"""
                )

        self.addCleanup(remove_guard)

        # The prior escrow fixture supplies dummy config; remove it only for this case.
        with self.target.transaction():
            for table in ("api_keys", "destinations"):
                self.target.execute(
                    f"DELETE FROM hookstride_data.{table} WHERE project_id = ANY(%s)",
                    (project_ids,),
                )
            self.target.execute(
                "DELETE FROM hookstride_data.projects WHERE id = %s", (project_ids[0],),
            )
        with self.assertRaises(GoEscrowConflict):
            publisher(self.target, **scope)
        with self.target.transaction():
            # A sibling conflict must roll back any earlier insertion and Django binding.
            self.assertIsNone(self.target.execute(
                "SELECT id FROM hookstride_data.projects WHERE id = %s", (project_ids[0],),
            ).fetchone())
            self.target.execute(
                "DELETE FROM hookstride_data.projects WHERE id = %s", (project_ids[1],),
            )
        grant.refresh_from_db()
        self.assertIsNone(grant.target_id)

        with self.assertRaises(GoEscrowConflict):
            publisher(self.target, **{**scope, "workspace_id": self.foreign.account_id})

        # Exact inert shape written by fleet discovery (#845).
        with self.target.transaction():
            self.target.execute(
                """INSERT INTO hookstride_data.projects
                   (id, active, monthly_limit, config_expires_at, config_generation)
                   VALUES (%s, false, 0, TIMESTAMPTZ '1970-01-01 00:00:00+00', 0)""",
                (project_ids[0],),
            )
            self.target.execute(
                "INSERT INTO hookstride_data.api_keys (project_id, digest) VALUES (%s, %s)",
                (project_ids[0], hashlib.sha256(uuid4().bytes).digest()),
            )
        with self.assertRaisesMessage(GoEscrowConflict, "already has runtime state"):
            publisher(self.target, **scope)
        with self.target.transaction():
            self.assertEqual(self.target.execute(
                """SELECT active, paid_pending_allocation_id, config_generation
                   FROM hookstride_data.projects WHERE id = %s""",
                (project_ids[0],),
            ).fetchone(), (False, None, 0))
            self.target.execute(
                "DELETE FROM hookstride_data.api_keys WHERE project_id = %s",
                (project_ids[0],),
            )
        grant.refresh_from_db()
        self.assertIsNone(grant.target_id)

        publisher(self.target, **scope)
        publisher(self.target, **scope)
        provision(self.target, **scope)
        prepare_managed_inbound_project(self.target, **scope, project_id=self.project.pk)
        grant.refresh_from_db()
        self.assertIsNotNone(grant.target_id)
        self.assertIsNone(grant.consumed)

        with self.assertRaises(DatabaseError) as frozen, self.target.transaction():
            self.target.execute(
                """UPDATE hookstride_data.projects SET active = true, config_generation = 1
                   WHERE id = %s""",
                (self.project.pk,),
            )
        self.assertEqual(frozen.exception.sqlstate, "23514")
        with self.target.transaction():
            rows = self.target.execute(
                """SELECT active, paid_pending_allocation_id, paid_pending_allocation_epoch
                   FROM hookstride_data.projects WHERE id = ANY(%s)""",
                (project_ids,),
            ).fetchall()
            self.assertEqual(rows, [(False, grant.pk, grant.epoch)] * 2)
            self.assertEqual(self.target.execute(
                "SELECT count(*) FROM hookstride_data.api_keys WHERE project_id = ANY(%s)",
                (project_ids,),
            ).fetchone()[0], 0)

    def test_prepares_paid_project_without_activating_or_spending(self):
        grant = self.reserve()
        scope = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        args = {**scope, "project_id": self.project.pk}
        with self.assertRaises(GoEscrowConflict):
            prepare_managed_inbound_project(self.target, **args)
        provision(self.target, **scope)
        with self.assertRaises(GoEscrowConflict):
            prepare_managed_inbound_project(self.target, **{**args, "project_id": self.foreign.pk})
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active = true WHERE id = %s",
                (self.project.pk,),
            )
        with self.assertRaises(GoEscrowConflict):
            prepare_managed_inbound_project(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active = false WHERE id = %s",
                (self.project.pk,),
            )
            self.target.execute(
                """UPDATE hookstride_data.workspace_intake_grants
                   SET allocation_epoch = allocation_epoch + 1 WHERE allocation_id = %s""",
                (grant.pk,),
            )
        with self.assertRaises(GoEscrowConflict):
            prepare_managed_inbound_project(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                """UPDATE hookstride_data.workspace_intake_grants
                   SET allocation_epoch = %s, expires_at = clock_timestamp() - interval '1 second'
                   WHERE allocation_id = %s""",
                (grant.epoch, grant.pk),
            )
        with self.assertRaises(GoEscrowConflict):
            prepare_managed_inbound_project(self.target, **args)
        with self.target.transaction():
            failed, = self.target.execute(
                """SELECT count(*) FROM hookstride_data.managed_inbound_authority
                   WHERE project_id = %s""",
                (self.project.pk,),
            ).fetchone()
            self.assertEqual(failed, 0)
            self.target.execute(
                """UPDATE hookstride_data.workspace_intake_grants SET expires_at = %s
                   WHERE allocation_id = %s""",
                (grant.expires_at, grant.pk),
            )
        prepare_managed_inbound_project(self.target, **args)
        with self.assertRaises(GoEscrowConflict):
            prepare_managed_inbound_project(self.target, **args)
        with self.target.transaction():
            prepared, expiry, active, consumed = self.target.execute(
                """SELECT a.prepared_allocation_id, a.expires_at, p.active, g.consumed
                   FROM hookstride_data.managed_inbound_authority a
                   JOIN hookstride_data.projects p ON p.id = a.project_id
                   JOIN hookstride_data.workspace_intake_grants g
                     ON g.allocation_id = a.prepared_allocation_id
                   WHERE a.project_id = %s""",
                (self.project.pk,),
            ).fetchone()
        self.assertEqual(prepared, grant.pk)
        self.assertEqual(expiry, grant.expires_at)
        self.assertFalse(active)
        self.assertEqual(consumed, 0)
        grant.refresh_from_db()
        self.assertIsNone(grant.consumed)
        self.assertIsNone(grant.observed_consumed)

    def test_crash_between_databases_and_duplicate_reconciliation(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        # A retry after Django committed but before Go received the grant.
        self.assertEqual(self.reserve(allocation_id=grant.pk).epoch, grant.epoch)
        provision(self.target, **args)
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active = true WHERE id = ANY(%s)",
                ([self.project.pk, self.sibling.pk],),
            )
        self.charge_go(self.project, 2)
        self.charge_go(self.sibling, 4)
        with self.assertRaises(DatabaseError) as exhausted:
            self.charge_go(self.sibling, 2)
        self.assertEqual(exhausted.exception.sqlstate, "HS429")
        self.sibling.is_active = False
        self.sibling.save(update_fields=["is_active"])
        with (
            patch.object(go_escrow, "_settle", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            seal_and_reconcile(self.target, **args)
        with self.assertRaises(GoEscrowConflict):
            provision(self.target, **args)
        with self.assertRaises(DatabaseError) as stale:
            self.charge_go(self.project, 1)
        self.assertEqual(stale.exception.sqlstate, "HSB02")

        settled = seal_and_reconcile(self.target, **args)
        resent = seal_and_reconcile(self.target, **args)
        self.assertEqual(settled.consumed, 6)
        self.assertEqual(resent.project_usage, {str(self.project.pk): 2, str(self.sibling.pk): 4})
        self.assertEqual(UsageMonthly.objects.get(project=self.sibling).go_events_ingested, 4)
        self.assertEqual(usage_snapshot(self.project)["flex_credits_remaining"], 4)
        with self.assertRaises(go_escrow.WorkspaceGoAllocation.DoesNotExist):
            provision(self.target, **{**args, "workspace_id": self.foreign.account_id})

    def test_seal_before_provision_keeps_a_tombstone(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        self.assertEqual(seal_and_reconcile(self.target, **args).consumed, 0)
        with self.assertRaises(GoEscrowConflict):
            provision(self.target, **args)
        with self.target.transaction():
            self.assertTrue(self.target.execute(
                """SELECT sealed_at IS NOT NULL FROM hookstride_data.workspace_intake_grants
                   WHERE allocation_id = %s AND allocation_epoch = %s""",
                (grant.pk, grant.epoch),
            ).fetchone()[0])

    def test_observed_usage_preserves_flex_hold_until_final_settlement(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        with self.assertRaisesMessage(GoEscrowConflict, "no matching provisioned"):
            reconcile_open_usage(self.target, **args)
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active = true WHERE id = ANY(%s)",
                ([self.project.pk, self.sibling.pk],),
            )
        self.charge_go(self.project, 2)
        first = reconcile_open_usage(self.target, **args)
        self.assertEqual(first.observed_consumed, 2)
        self.charge_go(self.sibling, 4)
        self.sibling.is_active = False
        self.sibling.save(update_fields=["is_active"])
        test_dsn = os.environ["HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"]
        with patch.dict(os.environ, {"HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL": test_dsn}):
            output = StringIO()
            call_command("reconcile_go_allocation_usage", workspace=self.owner.pk,
                         allocation=grant.pk, stdout=output)
        self.assertIn("6 reconciled events", output.getvalue())
        stale = go_escrow._publish_open_usage(
            self.owner.pk, grant.pk, 2, first.project_usage, first.usage_observed_at,
        )
        self.assertEqual(stale.observed_consumed, 6)
        self.assertIsNone(stale.consumed)
        self.assertEqual(UsageMonthly.objects.get(project=self.sibling).go_events_ingested, 4)

        user = get_user_model().objects.create_user(username="escrow-owner")
        AccountMembership.objects.create(account=self.owner, user=user, role="owner")
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get(f"/control/v1/projects/{self.project.pk}/usage/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["current"]["events_ingested"], 2)
        allowance = response.json()["allowance"]
        self.assertEqual(allowance["workspace_events_accepted"], 6)
        self.assertEqual(allowance["workspace_go_events_reconciled"], 6)
        self.assertEqual(allowance["workspace_go_events_reserved"], 7)
        self.assertEqual(
            allowance["workspace_go_usage_observed_at"], stale.usage_observed_at.isoformat(),
        )
        self.assertEqual(allowance["flex_credits_remaining"], 3)
        self.assertEqual(usage_snapshot(self.foreign)["workspace_go_events_reconciled"], 0)
        self.assertIsNone(usage_snapshot(self.foreign)["workspace_go_usage_observed_at"])
        consume_event_quota(self.project, quantity=3)
        with self.assertRaises(EventCreditsExhausted):
            consume_event_quota(self.project)

        settled = seal_and_reconcile(self.target, **args)
        self.assertEqual(settled.consumed, 6)
        self.assertIsNone(settled.observed_consumed)
        self.assertEqual(reconcile_open_usage(self.target, **args).consumed, 6)
        self.assertEqual(seal_and_reconcile(self.target, **args).consumed, 6)
        self.assertEqual(usage_snapshot(self.project)["flex_credits_remaining"], 1)
        self.assertEqual(usage_snapshot(self.project)["workspace_go_events_reserved"], 0)

    def test_open_usage_rejects_wrong_authority_and_mismatched_counters(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        with (
            patch.object(go_escrow, "_target_identity", return_value=uuid4()),
            self.assertRaisesMessage(GoEscrowConflict, "no matching provisioned"),
        ):
            reconcile_open_usage(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                """UPDATE hookstride_data.workspace_intake_grants SET consumed = 1
                   WHERE allocation_id = %s""",
                (grant.pk,),
            )
        with self.assertRaisesMessage(GoEscrowConflict, "does not match project counters"):
            reconcile_open_usage(self.target, **args)
        grant.refresh_from_db()
        self.assertIsNone(grant.observed_consumed)
        self.assertIsNone(grant.usage_observed_at)

    def test_mismatched_target_workspace_and_epoch_fail_closed(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        with self.target.transaction():
            self.target.execute(
                """INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
                   VALUES (%s, %s)""",
                (self.project.pk, self.foreign.account_id),
            )
        with self.assertRaises(GoEscrowConflict):
            provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id, month, allocation_id, allocation_epoch, allocated, expires_at)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (
                    self.owner.pk, grant.month, grant.pk, grant.epoch + 1,
                    grant.units, grant.expires_at,
                ),
            )
        with self.assertRaises(GoEscrowConflict):
            seal_and_reconcile(self.target, **args)


    def test_refund_seal_retries_and_preserves_accepted_usage(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.projects SET active = true WHERE id = %s",
                (self.project.pk,),
            )
        self.charge_go(self.project, 2)
        request_refund_seal(self.owner.pk, timezone.now(), timezone.now())
        with self.assertRaisesMessage(GoEscrowConflict, "awaiting a refund seal"):
            provision(self.target, **args)

        dsn = os.environ["HOOKSTRIDE_ESCROW_TEST_DATABASE_URL"]
        with patch.dict(os.environ, {"HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL": dsn}):
            with self.assertRaisesMessage(CommandError, "No refund seal request"):
                call_command(
                    "seal_refunded_go_allocation", workspace=self.foreign.account_id,
                    allocation=grant.pk,
                )
            for _ in range(2):
                output = StringIO()
                call_command(
                    "seal_refunded_go_allocation", workspace=self.owner.pk,
                    allocation=grant.pk, stdout=output,
                )
                self.assertIn("Reconciled 2 events", output.getvalue())

        grant.refresh_from_db()
        self.assertEqual(grant.consumed, 2)
        self.assertEqual(grant.project_usage, {str(self.project.pk): 2})
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.metadata["flex_credits"], 8)
        with self.assertRaises(DatabaseError) as sealed:
            self.charge_go(self.project, 1)
        self.assertEqual(sealed.exception.sqlstate, "HSB02")

    def test_wrong_authority_cannot_seal_grant(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        grant.refresh_from_db()
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.workspace_escrow_authority SET id = %s", (uuid4(),),
            )
        try:
            with self.assertRaisesMessage(GoEscrowConflict, "different Go database"):
                seal_and_reconcile(self.target, **args)
        finally:
            with self.target.transaction():
                self.target.execute(
                    "UPDATE hookstride_data.workspace_escrow_authority SET id = %s",
                    (grant.target_id,),
                )
        grant.refresh_from_db()
        self.assertIsNone(grant.consumed)

    def test_counter_mismatch_keeps_target_sealed_and_django_credits_held(self):
        grant = self.reserve()
        args = {"workspace_id": self.owner.pk, "allocation_id": grant.pk}
        provision(self.target, **args)
        with self.target.transaction():
            self.target.execute(
                "UPDATE hookstride_data.workspace_intake_grants SET consumed = 1 "
                "WHERE allocation_id = %s", (grant.pk,),
            )
        with self.assertRaisesMessage(GoEscrowConflict, "Target is sealed"):
            seal_and_reconcile(self.target, **args)
        grant.refresh_from_db()
        self.assertIsNone(grant.consumed)
        self.assertEqual(usage_snapshot(self.project)["flex_credits_remaining"], 3)
        with self.target.transaction():
            self.assertTrue(self.target.execute(
                "SELECT sealed_at IS NOT NULL FROM hookstride_data.workspace_intake_grants "
                "WHERE allocation_id = %s", (grant.pk,),
            ).fetchone()[0])
