import hashlib
import hmac
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue
from unittest.mock import patch

from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.alerts import django_recovery_observations
from apps.alerts.models import (
    DjangoDestinationRecoveryNotice,
    DjangoDestinationRecoveryState,
    DjangoRecoveryAuthority,
)
from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event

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
