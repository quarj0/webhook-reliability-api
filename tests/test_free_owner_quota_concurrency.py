"""PostgreSQL cross-workspace admission must not double-spend a Free pool."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import TransactionTestCase

from apps.controlplane.models import AccountMembership
from apps.projects.creation import create_project
from apps.webhooks.models import Account, FreeOwnerMonthlyUsage
from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota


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
