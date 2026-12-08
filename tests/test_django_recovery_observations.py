import hashlib
import hmac
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.alerts import django_recovery_observations
from apps.alerts.django_recovery_dispatch import (
    NOTICE_RETENTION,
    prune_django_recovery_notice_batch,
    reserve_django_recovery_poll,
    run_django_recovery_batch,
)
from apps.alerts.django_recovery_reservations import reserve_django_recovery
from apps.alerts.models import (
    AlertChannelDelivery,
    DjangoDestinationRecoveryNotice,
    DjangoDestinationRecoveryState,
    DjangoRecoveryAuthority,
    FailureAlertRateWindow,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from apps.alerts.recovery_tasks import deliver_recovery_alerts
from apps.controlplane.models import AccountMembership, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event
from config.celery import app as celery_app

SIGNING_SECRET = "synthetic-development-signing-key"


class SignedReceiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        timestamp = self.headers["X-Webhook-Timestamp"]
        signed = (timestamp or "").encode() + b"." + body
        expected = "v1=" + hmac.new(
            SIGNING_SECRET.encode(), signed, hashlib.sha256,
        ).hexdigest()
        actual = self.headers.get("X-Webhook-Signature", "")
        if not hmac.compare_digest(expected, actual):
            self.send_response(401)
        else:
            self.send_response(self.server.test_status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, _format, *_args):
        pass


@override_settings(
    WEBHOOK_EGRESS_PROXY="",
    WEBHOOK_MAX_ATTEMPTS=1,
    WEBHOOK_REQUEST_TIMEOUT_SECONDS=5,
)
class DjangoRecoveryObservationTests(TransactionTestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), SignedReceiver)
        self.server.test_status = 503
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        account = Account.objects.create(name="Recovery fixture", slug="django-recovery")
        project = Project.objects.create(account=account, name="Project", slug="fixture")
        self.endpoint = Endpoint.objects.create(
            project=project, name="Receiver", signing_secret=SIGNING_SECRET,
            url=f"http://127.0.0.1:{self.server.server_port}/fixture",
        )
        # Only the runner-owned loopback URL may pass this isolated validator.
        def assert_only_fixture(url, **kwargs):
            self.assertEqual(url, self.endpoint.url)

        validator = patch(
            "apps.webhooks.tasks.validate_public_webhook_url", side_effect=assert_only_fixture,
        )
        validator.start()
        self.addCleanup(validator.stop)
        publish = patch("apps.alerts.tasks.enqueue_terminal_failure.delay")
        publish.start()
        self.addCleanup(publish.stop)

    def enroll(self):
        return DjangoRecoveryAuthority.objects.create(project=self.endpoint.project, enabled=True)

    def test_go_history_project_never_collects_django_results(self):
        self.enroll()
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.endpoint.project_id)):
            for _ in range(2):
                self.deliver(self.make_event().pk)
        self.assertFalse(DjangoDestinationRecoveryState.objects.exists())
        self.assertFalse(DjangoDestinationRecoveryNotice.objects.exists())

    def test_generation_change_discards_late_result_and_resets_outage(self):
        authority = self.enroll()
        for _ in range(2):
            self.deliver(self.make_event().pk)
        self.assertEqual(DjangoDestinationRecoveryNotice.objects.count(), 1)
        self.server.test_status = 204
        original_fold = django_recovery_observations.record_receiver_outcome
        next_generation = uuid.uuid4()

        def rotate_before_result(**kwargs):
            self.assertEqual(kwargs["authority_generation"], authority.generation)
            with transaction.atomic():
                row = DjangoRecoveryAuthority.objects.select_for_update().get(pk=authority.pk)
                row.generation = next_generation
                row.save(update_fields=["generation"])
            return original_fold(**kwargs)

        late_result = self.make_event()
        with patch.object(django_recovery_observations, "record_receiver_outcome",
                          side_effect=rotate_before_result):
            self.deliver(late_result.pk)
        late_result.refresh_from_db()
        self.assertEqual(late_result.status, Event.Status.DELIVERED)
        self.assertEqual(DjangoDestinationRecoveryNotice.objects.count(), 1)
        self.deliver(self.make_event().pk)
        self.assertEqual(DjangoDestinationRecoveryNotice.objects.count(), 1)
        state = DjangoDestinationRecoveryState.objects.get()
        self.assertEqual(state.authority_generation, next_generation)
        self.assertFalse(state.outage_open)

    def make_private_recovery(self):
        project = self.endpoint.project
        owner = get_user_model().objects.create_user(
            username="owner@example.net", email="owner@example.net",
        )
        AccountMembership.objects.create(
            account=project.account, user=owner, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=owner, encrypted_secret="fixture", confirmed_at=timezone.now(),
        )
        ProjectSubscription.objects.update_or_create(
            project=project, defaults={"provider": "direct", "plan_code": "team"},
        )
        preference = RecoveryAlertPreference.objects.create(
            project=project, owner=owner, enabled=True, enabled_at=timezone.now(),
        )
        self.enroll()
        for _ in range(2):
            self.deliver(self.make_event().pk)
        self.server.test_status = 204
        self.deliver(self.make_event().pk)
        return preference, DjangoDestinationRecoveryNotice.objects.get(kind="delivery_recovered")

    @staticmethod
    def reserve_from_worker(notice_id):
        close_old_connections()
        try:
            return reserve_django_recovery(notice_id)
        finally:
            close_old_connections()

    def test_concurrent_recovery_reserves_once_without_entering_the_go_sender(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL reservation row locking.")
        preference, notice = self.make_private_recovery()
        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(self.reserve_from_worker, (notice.pk, notice.pk)))
        self.assertIsNotNone(ids[0])
        self.assertEqual(ids[0], ids[1])
        outbox = RecoveryAlertOutbox.objects.get()
        self.assertIsNone(outbox.sequence)
        self.assertEqual(outbox.django_notice_id, notice.pk)
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 1)
        preference.refresh_from_db()
        self.assertEqual(preference.last_sequence, 0)
        with (
            self.settings(GO_RECOVERY_ALERTS_ENABLED=True,
                          GO_DASHBOARD_PROJECT_ID=str(preference.project_id)),
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
        ):
            deliver_recovery_alerts()
        send.assert_not_called()
        outbox.refresh_from_db()
        self.assertEqual(outbox.status, "pending")

    def test_reservation_rejects_ineligible_owner_preference_and_stale_runtime(self):
        preference, notice = self.make_private_recovery()
        member = AccountMembership.objects.get(user=preference.owner)
        member.role = AccountMembership.Role.VIEWER
        member.save(update_fields=["role"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        member.role = AccountMembership.Role.OWNER
        member.save(update_fields=["role"])
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(preference.project_id)):
            self.assertIsNone(reserve_django_recovery(notice.pk))
        sub = ProjectSubscription.objects.get(project=preference.project)
        sub.plan_code = "free"
        sub.save(update_fields=["plan_code"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        sub.plan_code = "team"
        sub.save(update_fields=["plan_code"])
        preference.enabled = False
        preference.save(update_fields=["enabled"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        preference.enabled = True
        preference.enabled_at = timezone.now()
        preference.save(update_fields=["enabled", "enabled_at"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
        self.assertFalse(FailureAlertRateWindow.objects.exists())

    def enable_fixture_fanout(self, preference):
        ProjectAlertChannelMode.objects.create(project=preference.project)
        return ProjectAlertChannel.objects.create(
            project=preference.project, owner=preference.owner, kind="email", enabled=True,
        )

    def test_private_poll_checkpoints_without_sending_or_debiting_twice(self):
        preference, notice = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
            self.assertEqual(reserve_django_recovery_poll(preference.project_id), notice.pk)
            self.assertEqual(reserve_django_recovery_poll(preference.project_id), notice.pk)
            send.assert_not_called()
        authority = DjangoRecoveryAuthority.objects.get(pk=preference.project_id)
        self.assertEqual(authority.reservation_generation, authority.generation)
        self.assertEqual(authority.reservation_cursor, notice.pk)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "pending")
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 1)
        preference.refresh_from_db()
        self.assertEqual(preference.last_sequence, 0)

    def test_private_poll_cannot_checkpoint_across_authority_rotation(self):
        preference, _ = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        next_generation = uuid.uuid4()
        project_id = preference.project_id

        def rotate_before_checkpoint(notice_id):
            DjangoRecoveryAuthority.objects.filter(pk=project_id).update(
                generation=next_generation,
            )
            return reserve_django_recovery(notice_id)

        with patch(
            "apps.alerts.django_recovery_dispatch.reserve_django_recovery",
            side_effect=rotate_before_checkpoint,
        ):
            self.assertIsNone(reserve_django_recovery_poll(project_id))
        authority = DjangoRecoveryAuthority.objects.get(pk=project_id)
        self.assertIsNone(authority.reservation_generation)
        self.assertEqual(authority.reservation_cursor, 0)
        self.assertFalse(RecoveryAlertOutbox.objects.exists())

        self.server.test_status = 503
        for _ in range(2):
            self.deliver(self.make_event().pk)
        self.server.test_status = 204
        self.deliver(self.make_event().pk)
        recovered = DjangoDestinationRecoveryNotice.objects.get(
            authority_generation=next_generation, kind="delivery_recovered",
        )
        self.assertEqual(reserve_django_recovery_poll(project_id), recovered.pk)
        authority.refresh_from_db()
        self.assertEqual(authority.reservation_generation, next_generation)
        self.assertEqual(authority.reservation_cursor, recovered.pk)
        self.assertEqual(RecoveryAlertOutbox.objects.get().django_notice_id, recovered.pk)

    def test_registered_rehearsal_only_previews_matching_active_django_generation(self):
        preference, notice = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        authority = DjangoRecoveryAuthority.objects.get(pk=preference.project_id)
        project_id, generation = str(preference.project_id), str(authority.generation)
        celery_app.loader.import_default_modules()
        task = celery_app.tasks["apps.alerts.django_recovery_scheduler.rehearse"]

        def call(project=project_id, revision=generation):
            return task.apply(args=[project, revision], throw=True).get()

        with (
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
            patch("apps.alerts.fanout_worker.send_configured_external") as send_external,
        ):
            self.assertIsNone(call(revision=str(uuid.uuid4())))
            self.assertIsNone(call(project="invalid"))
            with self.settings(GO_DELIVERY_PROJECT_ID=project_id):
                self.assertIsNone(call())
            with self.settings(GO_DASHBOARD_PROJECT_ID=project_id):
                self.assertIsNone(call())
            preference.project.account.is_active = False
            preference.project.account.save(update_fields=["is_active"])
            self.assertIsNone(call())
            preference.project.account.is_active = True
            preference.project.account.save(update_fields=["is_active"])
            self.assertFalse(RecoveryAlertOutbox.objects.exists())
            self.assertFalse(FailureAlertRateWindow.objects.exists())

            self.assertEqual(call(), notice.pk)
            self.assertEqual(call(), notice.pk)
            send.assert_not_called()
            send_external.assert_not_called()

        authority.refresh_from_db()
        self.assertIsNone(authority.reservation_generation)
        self.assertEqual(authority.reservation_cursor, 0)
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
        self.assertFalse(AlertChannelDelivery.objects.exists())
        self.assertFalse(FailureAlertRateWindow.objects.exists())

    def test_private_batch_sends_exactly_one_recovery_email_and_prunes_settled(self):
        preference, notice = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
            cursor = run_django_recovery_batch(preference.project_id)
            self.assertEqual(cursor, notice.pk)
            run_django_recovery_batch(preference.project_id)
            send.assert_called_once()
        outgoing = send.call_args.args[0]
        self.assertEqual(outgoing.kind, "delivery_recovered")
        self.assertEqual(outgoing.destination_id, self.endpoint.pk)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "sent")
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 1)
        self.assertEqual(prune_django_recovery_notice_batch(), 0)
        self.assertEqual(
            prune_django_recovery_notice_batch(
                now=timezone.now() + NOTICE_RETENTION + NOTICE_RETENTION,
            ),
            2,
        )
        self.assertFalse(RecoveryAlertOutbox.objects.exists())

    def test_private_dispatch_revalidates_channel_revision_after_claim(self):
        from apps.alerts import fanout_worker

        preference, _ = self.make_private_recovery()
        channel = self.enable_fixture_fanout(preference)
        authorize = fanout_worker._authorize
        calls = 0

        def rotate_before_send(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                ProjectAlertChannel.objects.filter(pk=channel.pk).update(revision=uuid.uuid4())
            return authorize(*args, **kwargs)

        with (
            patch("apps.alerts.fanout_worker._authorize", side_effect=rotate_before_send),
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
        ):
            run_django_recovery_batch(preference.project_id)
        send.assert_not_called()
        self.assertEqual(calls, 2)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "suppressed")

    def test_private_dispatch_revalidates_recovery_plan_after_claim(self):
        from apps.alerts import fanout_worker

        preference, _ = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        authorize = fanout_worker._authorize
        calls = 0

        def downgrade_before_send(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                ProjectSubscription.objects.filter(project_id=preference.project_id).update(
                    plan_code="free",
                )
            return authorize(*args, **kwargs)

        with (
            patch("apps.alerts.fanout_worker._authorize", side_effect=downgrade_before_send),
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
        ):
            run_django_recovery_batch(preference.project_id)
        send.assert_not_called()
        self.assertEqual(calls, 2)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "suppressed")
        self.assertEqual(AlertChannelDelivery.objects.get().status, "suppressed")

    def test_retention_holds_live_claim_and_removes_expired_pending_source(self):
        preference, notice = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        self.assertIsNotNone(reserve_django_recovery(notice.pk))
        child = AlertChannelDelivery.objects.get()
        future = timezone.now() + NOTICE_RETENTION + timedelta(days=1)
        child.status = "sending"
        child.lease_until = future + timedelta(seconds=30)
        child.save(update_fields=["status", "lease_until"])
        self.assertEqual(prune_django_recovery_notice_batch(now=future), 1)
        self.assertTrue(DjangoDestinationRecoveryNotice.objects.filter(pk=notice.pk).exists())
        self.assertEqual(
            prune_django_recovery_notice_batch(now=future + timedelta(minutes=1)), 1,
        )
        self.assertFalse(RecoveryAlertOutbox.objects.exists())

    def make_event(self):
        return Event.objects.create(
            endpoint=self.endpoint, event_type="fixture.recovery", payload={"test": True},
        )

    @staticmethod
    def deliver(event_id):
        close_old_connections()
        try:
            deliver_event.run(str(event_id))
        finally:
            close_old_connections()

    def test_dormant_normal_delivery_has_no_recovery_side_effects(self):
        event = self.make_event()
        self.deliver(event.pk)
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertEqual(event.attempts.get().status_code, 503)
        self.assertFalse(DjangoDestinationRecoveryState.objects.exists())
        self.assertFalse(DjangoDestinationRecoveryNotice.objects.exists())

    def test_signed_receiver_outage_and_concurrent_recovery_are_recorded_once(self):
        self.enroll()
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL destination row locking.")
        for _ in range(3):
            event = self.make_event()
            self.deliver(event.pk)
            event.refresh_from_db()
            self.assertEqual(event.status, Event.Status.FAILED)
            self.assertEqual(event.attempts.get().status_code, 503)
        notice = DjangoDestinationRecoveryNotice.objects.get()
        self.assertEqual(notice.kind, "destination_unavailable")
        self.assertEqual(notice.attempt.status_code, 503)
        self.server.test_status = 204
        events = [self.make_event(), self.make_event()]
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.deliver, (event.pk for event in events)))
        for event in events:
            event.refresh_from_db()
            self.assertEqual(event.status, Event.Status.DELIVERED)
            self.assertEqual(event.attempts.get().status_code, 204)
        self.assertEqual(list(
            DjangoDestinationRecoveryNotice.objects.order_by("observed_at")
            .values_list("kind", "attempt__status_code")
        ), [("destination_unavailable", 503), ("delivery_recovered", 204)])
        self.assertFalse(DjangoDestinationRecoveryState.objects.get().outage_open)

    def test_endpoint_edit_during_result_lock_does_not_emit_stale_recovery(self):
        self.enroll()
        self.assert_result_ignored_after_endpoint_update(
            url=self.endpoint.url + "-changed", updated_at=timezone.now(),
        )

    def test_endpoint_pause_during_result_lock_does_not_emit_stale_recovery(self):
        self.enroll()
        self.assert_result_ignored_after_endpoint_update(is_active=False)

    def assert_result_ignored_after_endpoint_update(self, **updates):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row-lock visibility.")
        for _ in range(2):
            self.deliver(self.make_event().pk)
        notice = DjangoDestinationRecoveryNotice.objects.get()
        self.assertEqual(notice.kind, "destination_unavailable")
        self.server.test_status = 204
        recovery = self.make_event()
        worker_pids = Queue()

        fold = django_recovery_observations.record_receiver_outcome

        def record_result_connection(**kwargs):
            # The worker intentionally closes its pre-network database
            # connection; capture the new PID inside the result transaction.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                worker_pids.put(cursor.fetchone()[0])
            return fold(**kwargs)

        with (
            patch.object(django_recovery_observations, "record_receiver_outcome",
                         side_effect=record_result_connection),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            with transaction.atomic():
                Endpoint.objects.select_for_update().get(pk=self.endpoint.pk)
                # Cover both orders: the old writer waits here after its
                # unlocked check, while the fixed writer waits on the Endpoint.
                DjangoDestinationRecoveryState.objects.select_for_update().get(
                    destination=self.endpoint,
                )
                future = pool.submit(self.deliver, recovery.pk)
                waiter_pid = worker_pids.get(timeout=5)
                deadline = time.monotonic() + 5
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    editor_pid = cursor.fetchone()[0]
                    while True:
                        cursor.execute("SELECT pg_blocking_pids(%s)", [waiter_pid])
                        if editor_pid in cursor.fetchone()[0]:
                            break
                        self.assertFalse(future.done(), "Writer did not wait for the edit lock.")
                        if time.monotonic() >= deadline:
                            self.fail("Writer never reached the competing result lock.")
                        time.sleep(0.01)
                Endpoint.objects.filter(pk=self.endpoint.pk).update(**updates)
            future.result(timeout=10)

        recovery.refresh_from_db()
        self.assertEqual(recovery.status, Event.Status.DELIVERED)
        self.assertEqual(recovery.attempts.get().status_code, 204)
        self.assertEqual(DjangoDestinationRecoveryNotice.objects.count(), 1)
        self.assertTrue(DjangoDestinationRecoveryState.objects.get().outage_open)
