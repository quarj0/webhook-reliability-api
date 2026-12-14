from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from time import monotonic, sleep
from uuid import uuid4

from django.db import DatabaseError, close_old_connections, connection, transaction
from django.db.models import F
from django.test import TransactionTestCase, override_settings

from apps.events.django_admission import (
    AdmissionFreezeConflict,
    DjangoAdmissionFrozen,
    freeze_django_admission,
)
from apps.webhooks.models import Account, Project, UsageMonthly
from apps.webhooks.usage import consume_event_quota, current_period_start


@override_settings(GO_DELIVERY_PROJECT_ID="", GO_DASHBOARD_PROJECT_ID="")
class DjangoAdmissionFreezeTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires the PostgreSQL admission trigger and row locks.")
        self.workspace = Account.objects.create(name="Workspace", slug="freeze-workspace")
        self.project = Project.objects.create(
            account=self.workspace, name="Scoped", slug="scoped", monthly_event_quota=20,
        )
        self.sibling = Project.objects.create(
            account=self.workspace, name="Sibling", slug="sibling", monthly_event_quota=20,
        )
        self.usage = UsageMonthly.objects.create(
            project=self.project, period_start=current_period_start(),
        )
        self.epoch = uuid4()

    def freeze(self, *, epoch=None, workspace_id=None):
        freeze_django_admission(
            workspace_id=workspace_id or self.workspace.pk,
            project_id=self.project.pk,
            epoch=epoch or self.epoch,
        )

    def test_missing_active_trigger_cannot_publish_a_freeze_epoch(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE webhooks_usagemonthly "
                "DISABLE TRIGGER hookstride_django_admission_guard"
            )
        try:
            with self.assertRaises(AdmissionFreezeConflict):
                self.freeze()
            self.project.refresh_from_db()
            self.assertIsNone(self.project.django_admission_epoch)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE webhooks_usagemonthly "
                    "ENABLE TRIGGER hookstride_django_admission_guard"
                )

    def test_missing_epoch_guard_cannot_publish_freeze(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE webhooks_project DISABLE TRIGGER "
                "hookstride_django_admission_epoch_guard"
            )
        try:
            with self.assertRaises(AdmissionFreezeConflict):
                self.freeze()
            self.project.refresh_from_db()
            self.assertIsNone(self.project.django_admission_epoch)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE webhooks_project ENABLE TRIGGER "
                    "hookstride_django_admission_epoch_guard"
                )

    def test_stale_project_save_cannot_clear_or_replace_committed_epoch(self):
        stale = Project.objects.get(pk=self.project.pk)
        self.assertIsNone(stale.django_admission_epoch)
        self.freeze()
        stale.name = "Stale admin form"
        with self.assertRaises(DatabaseError) as failure, transaction.atomic():
            stale.save()
        self.assertEqual(failure.exception.__cause__.sqlstate, "HSF02")
        for epoch in (None, uuid4()):
            with self.assertRaises(DatabaseError) as failure, transaction.atomic():
                Project.objects.filter(pk=self.project.pk).update(django_admission_epoch=epoch)
            self.assertEqual(failure.exception.__cause__.sqlstate, "HSF02")
        stale.save(update_fields=["name"])
        self.project.refresh_from_db()
        self.assertEqual(self.project.name, "Stale admin form")
        self.assertEqual(self.project.django_admission_epoch, self.epoch)
        self.project.name = "Fresh edit"
        self.project.save()
        self.freeze()
        with self.assertRaises(DjangoAdmissionFrozen):
            consume_event_quota(self.project)
        with self.assertRaises(DatabaseError) as failure, transaction.atomic():
            UsageMonthly.objects.filter(pk=self.usage.pk).update(
                events_ingested=F("events_ingested") + 1,
            )
        self.assertEqual(failure.exception.__cause__.sqlstate, "HSF01")
        self.assertEqual(consume_event_quota(self.sibling).events_ingested, 1)

    def test_scope_idempotency_and_go_usage_are_independent(self):
        with self.assertRaises(AdmissionFreezeConflict):
            self.freeze(workspace_id=uuid4())
        self.freeze()
        self.freeze()
        with self.assertRaises(AdmissionFreezeConflict):
            self.freeze(epoch=uuid4())
        self.project.refresh_from_db()
        self.assertEqual(self.project.django_admission_epoch, self.epoch)
        with self.assertRaises(DjangoAdmissionFrozen):
            consume_event_quota(self.project)
        self.assertEqual(consume_event_quota(self.sibling).events_ingested, 1)
        UsageMonthly.objects.filter(pk=self.usage.pk).update(go_events_ingested=1)
        self.usage.refresh_from_db()
        self.assertEqual(self.usage.events_ingested, 0)
        self.assertEqual(self.usage.go_events_ingested, 1)

    def test_freeze_waits_for_old_metering_and_fences_a_stale_transaction(self):
        charged, stale_started, freeze_started = Event(), Event(), Event()
        allow_old_commit, allow_stale_charge = Event(), Event()
        identifiers, mutex = {}, Lock()

        def identify(name):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            with mutex:
                identifiers[name] = pid

        def old_meter():
            close_old_connections()
            try:
                with transaction.atomic():
                    identify("old")
                    # Raw ORM metering ignores the new application guard, as an
                    # already-running old Django release would.
                    UsageMonthly.objects.filter(pk=self.usage.pk).update(
                        events_ingested=F("events_ingested") + 1,
                    )
                    charged.set()
                    if not allow_old_commit.wait(10):
                        raise TimeoutError("old transaction was not released")
            finally:
                close_old_connections()

        def stale_meter():
            close_old_connections()
            try:
                try:
                    with transaction.atomic():
                        before = Project.objects.get(pk=self.project.pk).django_admission_epoch
                        self.assertIsNone(before)
                        stale_started.set()
                        if not allow_stale_charge.wait(10):
                            raise TimeoutError("stale transaction was not released")
                        UsageMonthly.objects.filter(pk=self.usage.pk).update(
                            events_ingested=F("events_ingested") + 1,
                        )
                except DatabaseError as exc:
                    return exc.__cause__.sqlstate
                return None
            finally:
                close_old_connections()

        def freezer():
            close_old_connections()
            try:
                identify("freeze")
                freeze_started.set()
                self.freeze()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=3) as workers:
            old = workers.submit(old_meter)
            stale = workers.submit(stale_meter)
            try:
                self.assertTrue(charged.wait(5), "old transaction never metered")
                self.assertTrue(stale_started.wait(5), "stale transaction never started")
                freezing = workers.submit(freezer)
                self.assertTrue(freeze_started.wait(5), "freeze transaction never started")
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_blocking_pids(%s)", (identifiers["freeze"],))
                        blocked_by = cursor.fetchone()[0]
                    if identifiers["old"] in blocked_by:
                        break
                    sleep(0.02)
                else:
                    self.fail("PostgreSQL did not report the freeze waiting on old admission.")
                self.assertFalse(freezing.done())
                allow_old_commit.set()
                old.result(timeout=5)
                freezing.result(timeout=5)
                allow_stale_charge.set()
                self.assertEqual(stale.result(timeout=5), "HSF01")
            finally:
                allow_old_commit.set()
                allow_stale_charge.set()

        self.project.refresh_from_db()
        self.usage.refresh_from_db()
        self.assertEqual(self.project.django_admission_epoch, self.epoch)
        self.assertEqual(self.usage.events_ingested, 1)
        self.assertEqual(self.usage.go_events_ingested, 0)
