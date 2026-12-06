import hashlib
import hmac
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings

from apps.alerts.models import DjangoDestinationRecoveryNotice, DjangoDestinationRecoveryState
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

    @patch("apps.alerts.django_recovery_observations.collection_active", return_value=True)
    def test_signed_receiver_outage_and_concurrent_recovery_are_recorded_once(self, _enabled):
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
