"""Live PostgreSQL/Redis tests. Set HOOKSTRIDE_TEST_REDIS_URL to a disposable Redis DB."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from unittest import skipUnless
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from django.db import connection, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from kombu.exceptions import OperationalError

from apps.webhooks.delivery_recovery import recover_delivery_queue
from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import deliver_event

redis_url = os.environ.get("HOOKSTRIDE_TEST_REDIS_URL", "")


@skipUnless(connection.vendor == "postgresql", "Requires real PostgreSQL row locks")
class DeliveryRecoveryPostgresTests(TransactionTestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        project = Project.objects.create(account=account, name="Test", slug="test")
        endpoint = Endpoint.objects.create(
            project=project, name="Target", url="https://example.com/events",
        )
        self.event = Event.objects.create(endpoint=endpoint, event_type="webhook.test", payload={})

    def expire_lease(self):
        Event.objects.filter(pk=self.event.pk).update(
            delivery_lease_until=timezone.now() - timedelta(seconds=1),
        )

    @patch.object(deliver_event, "apply_async")
    def test_overlapping_recovery_sweeps_publish_one_wakeup(self, publish):
        def sweep():
            try:
                return recover_delivery_queue()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(lambda _: sweep(), range(4))), 1)
        publish.assert_called_once()
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PENDING)
        self.assertEqual(self.event.attempt_count, 0)

    @patch.object(deliver_event, "apply_async")
    def test_broker_failure_cleanup_times_out_on_an_event_lock(self, publish):
        locked = ThreadEvent()
        release = ThreadEvent()
        event_id = self.event.pk

        def hold_event_lock():
            try:
                with transaction.atomic():
                    Event.objects.select_for_update().get(pk=event_id)
                    locked.set()
                    release.wait(timeout=8)
            finally:
                connections.close_all()

        def fail_publish(*args, **kwargs):
            locker = pool.submit(hold_event_lock)
            if not locked.wait(timeout=5):
                locker.result(timeout=1)
                self.fail("fixture did not lock the reserved event")
            raise OperationalError("broker unavailable")

        with ThreadPoolExecutor(max_workers=1) as pool:
            publish.side_effect = fail_publish
            try:
                with (
                    self.assertLogs("apps.webhooks.delivery_recovery", level="WARNING") as logs,
                    self.assertRaises(OperationalError),
                ):
                    recover_delivery_queue()
                self.assertIn("delivery_recovery_cleanup_failed", "\n".join(logs.output))
                self.assertEqual(recover_delivery_queue(), 0)
            finally:
                release.set()

        self.event.refresh_from_db()
        self.assertGreater(self.event.delivery_publish_after, timezone.now())
        self.assertEqual(self.event.attempt_count, 0)

        Event.objects.filter(pk=event_id).update(delivery_publish_after=timezone.now())
        publish.side_effect = None
        self.assertEqual(recover_delivery_queue(), 1)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_postgres_result_write_failure_rolls_back_and_recovers_same_id(self, stream, validate):
        response = Mock(status_code=204, headers={})
        response.iter_bytes.return_value = []
        stream.return_value.__enter__.return_value = response
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE webhooks_deliveryattempt ADD CONSTRAINT "
                "recovery_fixture_reject CHECK (false) NOT VALID",
            )
        try:
            with self.assertLogs("apps.webhooks.delivery_recovery", level="ERROR"):
                deliver_event.run(str(self.event.pk))
        finally:
            with connection.cursor() as cursor:
                cursor.execute("ALTER TABLE webhooks_deliveryattempt DROP CONSTRAINT "
                               "recovery_fixture_reject")
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DELIVERING)
        self.assertEqual(self.event.attempt_count, 0)
        self.assertFalse(self.event.attempts.exists())
        self.assertFalse(UsageMonthly.objects.exists())

        self.expire_lease()
        deliver_event.run(str(self.event.pk))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.DELIVERED)
        self.assertEqual(self.event.attempt_count, 1)
        self.assertEqual(self.event.attempts.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().delivery_attempts, 1)
        self.assertEqual(
            [call.kwargs["headers"]["X-Webhook-Id"] for call in stream.call_args_list],
            [str(self.event.pk)] * 2,
        )

    @skipUnless(redis_url, "Requires disposable Redis")
    @override_settings(WEBHOOK_DATABASE_IDLE_MODE=True)
    def test_worker_kill_and_redis_outage_recover_without_beat(self):
        from django.conf import settings

        parsed_redis = urlparse(redis_url)
        db = connection.settings_dict
        if (
            parsed_redis.hostname != "127.0.0.1"
            or parsed_redis.path != "/15"
            or db["HOST"] != "127.0.0.1"
            or not db["NAME"].startswith("test_")
        ):
            self.fail("Delivery integration test requires disposable loopback Redis and PostgreSQL")

        queue = "delivery-recovery-fixture-" + uuid.uuid4().hex
        database_url = (
            f"postgresql://{db['USER']}:{db['PASSWORD']}@127.0.0.1:{db['PORT']}/"
            f"{db['NAME']}?sslmode=disable"
        )
        original = deliver_event.app.connection_for_write

        def from_fixture_broker(**kwargs):
            return original(url=redis_url, **kwargs)

        def publish_into_fixture(*, args, producer, retry):
            return real_publish(args=args, producer=producer, retry=retry, queue=queue)

        real_publish = deliver_event.apply_async

        with tempfile.TemporaryDirectory(prefix="delivery-crash-") as tmp:
            receipts = Path(tmp) / "receipts"
            base_env = {
                **os.environ,
                "DJANGO_SETTINGS_MODULE": "config.settings", "DJANGO_DEBUG": "1",
                "DATABASE_URL": database_url, "WEBHOOK_DATABASE_IDLE_MODE": "1",
                "CELERY_BROKER_URL": redis_url, "CELERY_RESULT_BACKEND": redis_url,
                "DELIVERY_FIXTURE_QUEUE": queue, "DELIVERY_FIXTURE_RECEIPTS": str(receipts),
                "WEBHOOK_REQUEST_TIMEOUT_SECONDS": "10",
                "WEBHOOK_SIGNING_KEYS": settings.WEBHOOK_SIGNING_KEYS,
                "WEBHOOK_SIGNING_ALLOW_PLAINTEXT": "0",
                "WEBHOOK_SIGNING_ACTIVE_KEY_ID": settings.WEBHOOK_SIGNING_ACTIVE_KEY_ID,
            }

            def start_worker(block):
                return subprocess.Popen(
                    [sys.executable, "-m", "tests.delivery_worker_fixture"],
                    env={**base_env, "DELIVERY_FIXTURE_BLOCK": "1" if block else "0"},
                )

            with (
                patch.object(deliver_event.app, "connection_for_write", from_fixture_broker),
                patch.object(deliver_event, "apply_async", side_effect=publish_into_fixture),
            ):
                self.assertTrue(settings.WEBHOOK_DATABASE_IDLE_MODE)
                self.assertEqual(recover_delivery_queue(), 1)
                first = start_worker(block=True)
                try:
                    self.wait_for(lambda: receipts.exists() and receipts.read_text())
                    first.kill()
                    first.wait(timeout=10)
                finally:
                    if first.poll() is None:
                        first.kill()
                        first.wait(timeout=10)

                self.event.refresh_from_db()
                self.assertEqual(self.event.status, Event.Status.DELIVERING)
                self.assertEqual(self.event.attempt_count, 0)
                self.assertEqual(recover_delivery_queue(), 0)
                self.expire_lease()

                # Use a bound but closed-to-connections port to exercise the real
                # kombu/Redis exception path rather than a fake publish failure.
                with socket.socket() as unavailable:
                    unavailable.bind(("127.0.0.1", 0))
                    down = f"redis://127.0.0.1:{unavailable.getsockname()[1]}/15"
                    with (
                        patch.object(deliver_event.app, "connection_for_write",
                                     lambda **kwargs: original(url=down, **kwargs)),
                        self.assertRaises(OperationalError),
                    ):
                        recover_delivery_queue()
                self.event.refresh_from_db()
                self.assertEqual(self.event.attempt_count, 0)
                self.assertIsNone(self.event.delivery_publish_after)

                self.assertEqual(recover_delivery_queue(), 1)
                second = start_worker(block=False)
                try:
                    self.wait_for(
                        lambda: Event.objects.filter(pk=self.event.pk, status="delivered").exists(),
                    )
                finally:
                    second.terminate()
                    try:
                        second.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        second.kill()
                        second.wait(timeout=10)
                self.event.refresh_from_db()
                self.assertEqual(self.event.attempt_count, 1)
                self.assertEqual(self.event.attempts.count(), 1)
                self.assertEqual(receipts.read_text().splitlines(), [str(self.event.pk)] * 2)

    def wait_for(self, condition):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        self.fail("Timed out waiting for live delivery fixture")
