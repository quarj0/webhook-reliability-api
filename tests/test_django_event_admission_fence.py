from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from threading import Event as Signal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.events.django_admission import AdmissionFreezeConflict, freeze_django_admission
from apps.ingress.models import EventRoute, IncomingMessage, IncomingRouteReceipt, IncomingSource
from apps.ingress.views import MessageRedispatchView
from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.usage import consume_event_quota


@override_settings(
    GO_DELIVERY_PROJECT_ID="",
    GO_DASHBOARD_PROJECT_ID="",
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=urlsafe_b64encode(b"f" * 32).decode(),
)
class DjangoEventAdmissionFenceTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires the deferred PostgreSQL event admission guard.")
        self.workspace = Account.objects.create(name="Scoped workspace", slug="event-fence")
        self.project = Project.objects.create(
            account=self.workspace, name="Scoped", slug="scoped", monthly_event_quota=20,
        )
        self.sibling = Project.objects.create(
            account=self.workspace, name="Sibling", slug="sibling", monthly_event_quota=20,
        )
        self.endpoint = self.destination(self.project, "primary")
        self.epoch = uuid4()

    @staticmethod
    def destination(project, name):
        return Endpoint.objects.create(
            project=project, name=name, url="https://receiver.example.test/hooks",
        )

    def freeze(self):
        freeze_django_admission(
            workspace_id=self.workspace.pk, project_id=self.project.pk, epoch=self.epoch,
        )

    def legacy_event(self, endpoint=None, **kwargs):
        return Event.objects.create(
            endpoint=endpoint or self.endpoint, payload={"test": True}, event_type="test.event",
            **kwargs,
        )

    def redispatch(self, message):
        request = APIRequestFactory().post("/redispatch/")
        force_authenticate(
            request, user=SimpleNamespace(is_authenticated=True),
            token=SimpleNamespace(project=self.project),
        )
        return MessageRedispatchView.as_view()(request, id=message.pk)

    def test_real_redispatch_and_replay_work_before_freeze_but_cannot_add_events_after(self):
        source = IncomingSource.objects.create(
            project=self.project, name="Fixture", provider=IncomingSource.Provider.CUSTOM,
            signing_secret="synthetic-not-used",
        )
        first = EventRoute.objects.create(source=source, endpoint=self.endpoint)
        message = IncomingMessage.objects.create(
            source=source, event_type="test.event", external_id=uuid4().hex,
            content_hash="0" * 64, payload={"test": True},
        )
        with patch("apps.ingress.views.deliver_event.delay") as enqueue:
            self.assertEqual(self.redispatch(message).status_code, 200)
            enqueue.assert_called_once()

        terminal = self.legacy_event(status=Event.Status.FAILED)
        with transaction.atomic():
            consume_event_quota(self.project)
            replay = self.legacy_event(replayed_from=terminal)
        # Older unkeyed intake takes the opposite application-level order;
        # the deferred trigger must not introduce an earlier project lock.
        with transaction.atomic():
            self.legacy_event()
            consume_event_quota(self.project)

        second = EventRoute.objects.create(
            source=source, endpoint=self.destination(self.project, "secondary"),
        )
        self.freeze()
        with patch("apps.ingress.views.deliver_event.delay") as enqueue:
            with self.assertRaises(DatabaseError) as blocked:
                self.redispatch(message)
            self.assertEqual(blocked.exception.__cause__.sqlstate, "HSF01")
            enqueue.assert_not_called()
        self.assertTrue(IncomingRouteReceipt.objects.filter(
            message=message, endpoint=first.endpoint,
        ).exists())
        self.assertFalse(IncomingRouteReceipt.objects.filter(
            message=message, endpoint=second.endpoint,
        ).exists())
        self.assertFalse(Event.objects.filter(endpoint=second.endpoint).exists())

        # Existing delivery retries and terminal records remain independent.
        Event.objects.filter(pk=replay.pk).update(status=Event.Status.DELIVERING)
        Event.objects.filter(pk=replay.pk).update(status=Event.Status.PENDING)
        Event.objects.filter(pk=replay.pk).update(status=Event.Status.DELIVERED)
        with self.assertRaises(DatabaseError) as reopen:
            Event.objects.filter(pk=terminal.pk).update(status=Event.Status.PENDING)
        self.assertEqual(reopen.exception.__cause__.sqlstate, "HSF01")
        terminal.refresh_from_db()
        self.assertEqual(terminal.status, Event.Status.FAILED)
        self.legacy_event(self.destination(self.sibling, "sibling"))

    def test_legacy_insert_before_freeze_cannot_commit_after_that_epoch(self):
        inserted, allow_commit = Signal(), Signal()

        def old_writer():
            try:
                try:
                    with transaction.atomic():
                        self.legacy_event()
                        inserted.set()
                        if not allow_commit.wait(10):
                            raise TimeoutError("old writer was not released")
                except DatabaseError as exc:
                    return exc.__cause__.sqlstate
                return None
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as workers:
            old = workers.submit(old_writer)
            try:
                self.assertTrue(inserted.wait(5), "legacy event INSERT never finished")
                # Freeze must not wait for the INSERT itself. This writer has
                # not taken the project lock to meter or commit yet.
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '2s'")
                try:
                    self.freeze()
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute("RESET lock_timeout")
                self.assertFalse(old.done())
            finally:
                allow_commit.set()
            self.assertEqual(old.result(timeout=5), "HSF01")
        self.assertFalse(Event.objects.filter(endpoint=self.endpoint).exists())
        self.project.refresh_from_db()
        self.assertEqual(self.project.django_admission_epoch, self.epoch)

    def test_stale_snapshot_aborts_entire_batch_and_releases_sibling(self):
        other = self.destination(self.sibling, "other")

        def publish():
            try:
                self.freeze()
            finally:
                connection.close()

        # A legacy writer has already queued two deferred trigger checks.
        # Committing a project freeze on a second connection must invalidate
        # its old snapshot, including the otherwise valid sibling event.
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaises(DatabaseError) as aborted,
            transaction.atomic(),
        ):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cursor.execute("SET LOCAL lock_timeout = '3s'")
            self.legacy_event(other)
            self.legacy_event()
            pool.submit(publish).result(timeout=5)
        self.assertEqual(aborted.exception.__cause__.sqlstate, "40001")
        self.assertFalse(Event.objects.filter(endpoint__in=[self.endpoint, other]).exists())
        with self.assertRaises(DatabaseError) as retried:
            self.legacy_event()
        self.assertEqual(retried.exception.__cause__.sqlstate, "HSF01")
        self.assertTrue(self.legacy_event(other).pk)

    def test_deleted_event_does_not_prevent_same_transaction_erasure(self):
        self.freeze()
        with transaction.atomic():
            temporary = self.legacy_event()
            event_id = temporary.pk
            temporary.delete()
        self.assertFalse(Event.objects.filter(pk=event_id).exists())
        with self.assertRaises(DatabaseError) as blocked:
            self.legacy_event()
        self.assertEqual(blocked.exception.__cause__.sqlstate, "HSF01")

    def test_freeze_refuses_when_event_guard_is_disabled(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE webhooks_event DISABLE TRIGGER "
                "hookstride_django_event_admission_guard"
            )
        try:
            with self.assertRaises(AdmissionFreezeConflict):
                self.freeze()
            self.project.refresh_from_db()
            self.assertIsNone(self.project.django_admission_epoch)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE webhooks_event ENABLE TRIGGER "
                    "hookstride_django_event_admission_guard"
                )

    def test_rekeyed_pending_insert_cannot_escape_deferred_freeze(self):
        self.freeze()
        with self.assertRaises(DatabaseError) as blocked, transaction.atomic():
            event = self.legacy_event()
            Event.objects.filter(pk=event.pk).update(id=uuid4())
        self.assertEqual(blocked.exception.__cause__.sqlstate, "HSF01")
        self.assertFalse(Event.objects.filter(endpoint=self.endpoint).exists())

    def test_endpoint_cannot_reparent_pending_work_into_frozen_project(self):
        other = self.destination(self.sibling, "other")
        self.legacy_event(endpoint=other)
        self.freeze()
        with self.assertRaises(DatabaseError) as blocked, transaction.atomic():
            Endpoint.objects.filter(pk=other.pk).update(project=self.project)
        self.assertEqual(blocked.exception.__cause__.sqlstate, "HSF03")
        other.refresh_from_db()
        self.assertEqual(other.project_id, self.sibling.pk)

    def test_disabled_endpoint_guard_blocks_freeze(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE webhooks_endpoint DISABLE TRIGGER hookstride_endpoint_scope_guard"
            )
        try:
            with self.assertRaises(AdmissionFreezeConflict):
                self.freeze()
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE webhooks_endpoint ENABLE TRIGGER hookstride_endpoint_scope_guard"
                )

    def test_rollback_refuses_frozen_scope_then_restores_guards_after_dry_run(self):
        from importlib import import_module

        migration = import_module("apps.webhooks.migrations.0017_django_event_admission_fence")
        with transaction.atomic(), connection.schema_editor(atomic=False) as editor:
            migration.remove_guard(Event._meta.apps, editor)
            transaction.set_rollback(True)
        self.freeze()
        with (
            self.assertRaisesRegex(RuntimeError, "while a project is frozen"),
            transaction.atomic(),
            connection.schema_editor(atomic=False) as editor,
        ):
            migration.remove_guard(Event._meta.apps, editor)
