"""PostgreSQL cross-workspace admission must not double-spend a Free pool."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings

from apps.controlplane.models import AccountMembership
from apps.projects.creation import create_project
from apps.webhooks.models import Account, FreeOwnerMonthlyUsage, UsageMonthly
from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota, current_period_start


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row locks required")
class FreeOwnerQuotaConcurrencyTests(TransactionTestCase):
    def test_two_owned_workspaces_cannot_both_claim_last_unit(self):
        owner = get_user_model().objects.create_user(username="shared-free-owner")
        projects = []
        for name in ("one", "two"):
            workspace = Account.objects.create(name=name, slug=name)
            AccountMembership.objects.create(account=workspace, user=owner, role="owner")
            projects.append(create_project(account_id=workspace.pk, name=name, slug="default"))

        consume_event_quota(projects[0], quantity=settings.CONTROL_DEFAULT_EVENT_QUOTA - 1)
        simultaneous = Barrier(2, timeout=10)

        def send(project):
            close_old_connections()
            try:
                simultaneous.wait()
                consume_event_quota(project)
                return True
            except EventQuotaExceeded:
                return False
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(send, projects)), [True, False])
        self.assertEqual(
            FreeOwnerMonthlyUsage.objects.get(owner=owner).used,
            settings.CONTROL_DEFAULT_EVENT_QUOTA,
        )

    @override_settings(CONTROL_DEFAULT_EVENT_QUOTA=2)
    def test_same_owner_inserts_one_pool_and_seeds_legacy_usage_once(self):
        owner = get_user_model().objects.create_user(username="initial-free-owner")
        projects = []
        for slug in ("initial-first", "initial-second"):
            workspace = Account.objects.create(name=slug, slug=slug)
            AccountMembership.objects.create(account=workspace, user=owner, role="owner")
            projects.append(create_project(account_id=workspace.pk, name=slug, slug="default"))

        period = current_period_start()
        UsageMonthly.objects.create(
            project=projects[0], period_start=period, events_ingested=1, monthly_plan_events=1,
        )
        self.assertFalse(FreeOwnerMonthlyUsage.objects.filter(owner=owner).exists())
        simultaneous_insert = Barrier(2, timeout=15)

        def wait_for_other_insert(execute, sql, params, many, context):
            if sql.startswith('INSERT INTO "webhooks_freeownermonthlyusage"'):
                # Both transactions have already observed that no pool row exists.
                simultaneous_insert.wait()
            return execute(sql, params, many, context)

        def send(project):
            close_old_connections()
            try:
                with connection.execute_wrapper(wait_for_other_insert):
                    consume_event_quota(project)
                return "accepted"
            except EventQuotaExceeded as exc:
                self.assertIn("shared monthly", str(exc))
                return "rejected"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertCountEqual(list(workers.map(send, projects)), ["accepted", "rejected"])
        ledger = FreeOwnerMonthlyUsage.objects.get(owner=owner, period_start=period)
        self.assertEqual(ledger.used, 2)
        self.assertEqual(
            sum(
                UsageMonthly.objects.filter(project__in=projects, period_start=period)
                .values_list("events_ingested", flat=True)
            ),
            2,
        )
