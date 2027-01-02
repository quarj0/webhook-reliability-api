"""Real loopback HTTP/CLI integration and PostgreSQL concurrency checks."""

import hashlib
import hmac
import json
import os
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from unittest import skipUnless

import httpx
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection, connections, transaction
from django.test import LiveServerTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.local_forwarding import prune_expired_sessions
from apps.ingress.models import IncomingSource, LocalForwardingDelivery, LocalForwardingSession
from apps.webhooks.models import Account, Project

SETTINGS = {
    "WEBHOOK_INGRESS_ENABLED": True,
    "WEBHOOK_LOCAL_FORWARDING_ENABLED": True,
    "WEBHOOK_INGRESS_ENCRYPTION_KEY": "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
}


def fixture():
    cache.clear()
    user = get_user_model().objects.create_user(username="live-local-test")
    account = Account.objects.create(name="Local test only", slug="local-live-test")
    project = Project.objects.create(account=account, name="Local", slug="local")
    AccountMembership.objects.create(user=user, account=account, role="developer")
    token, raw = ControlToken.issue(
        user=user, name="Local integration test", expires_at=timezone.now() + timedelta(hours=1)
    )
    source = IncomingSource.objects.create(
        project=project, name="Local custom source", provider="custom", signing_secret="local-only"
    )
    return project, source, token, raw


def signed_post(client, source, number):
    raw = json.dumps({"id": str(number), "type": "local.test", "data": {"number": number}}).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(b"local-only", timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return client.post(
        f"/ingest/v1/{source.pk}/",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": "sha256=" + signature,
        },
    )


@skipUnless(
    (Path(__file__).resolve().parents[1] / "cli/.venv/bin/python").exists(),
    "Install CLI dev dependencies for the real loopback integration test",
)
@override_settings(**SETTINGS)
class LiveLocalForwardingTest(LiveServerTestCase):
    def test_real_cli_receives_verified_webhook_and_revokes_on_sigint(self):
        project, source, _, raw_token = fixture()
        received = threading.Event()
        requests = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append(
                    (
                        self.path,
                        dict(self.headers),
                        json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                    )
                )
                self.send_response(204)
                self.end_headers()
                received.set()

            def log_message(self, *_args):
                pass

        receiver = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        thread = threading.Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        root = Path(__file__).resolve().parents[1]
        executable = root / "cli/.venv/bin/python"
        self.assertTrue(executable.exists(), "Install CLI dev dependencies before this test.")
        api_origin = self.live_server_url.replace("localhost", "127.0.0.1")
        process = subprocess.Popen(
            [
                str(executable),
                "-m",
                "hookstride_cli.main",
                "--env",
                "dev",
                "--api-url",
                api_origin,
                "--project",
                str(project.pk),
                "listen",
                str(receiver.server_port),
                "--path",
                "/webhooks",
                "--source",
                str(source.pk),
                "--ttl",
                "60",
            ],
            env={
                **os.environ,
                "HOOKSTRIDE_CONTROL_TOKEN": raw_token,
                "HOOKSTRIDE_CONFIG_FILE": str(root / ".test-listen-unused.json"),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        output = ""
        try:
            deadline = time.monotonic() + 12
            while not LocalForwardingSession.objects.exists() and time.monotonic() < deadline:
                if process.poll() is not None:
                    output = process.communicate()[0]
                    self.fail("CLI exited before establishing a local session")
                time.sleep(0.1)
            self.assertTrue(LocalForwardingSession.objects.exists())
            with httpx.Client(base_url=api_origin, trust_env=False) as client:
                response = signed_post(client, source, "live-only")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(
                received.wait(10), "Loopback receiver did not receive the verified event"
            )
            deadline = time.monotonic() + 5
            while not LocalForwardingDelivery.objects.filter(
                acknowledged_at__isnull=False
            ).exists():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.1)
            process.send_signal(signal.SIGINT)
            output = process.communicate(timeout=10)[0]
            self.assertEqual(process.returncode, 0)
            self.assertEqual(len(requests), 1)
            path, headers, envelope = requests[0]
            self.assertEqual(path, "/webhooks")
            self.assertEqual(envelope["id"], response.json()["id"])
            self.assertEqual(envelope["source_id"], str(source.pk))
            self.assertEqual(headers["X-Hookstride-Local-Event-Id"], envelope["id"])
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("X-Webhook-Signature", headers)
            self.assertIsNotNone(LocalForwardingSession.objects.get().revoked_at)
            self.assertNotIn(raw_token, output)
            self.assertNotIn("local-only", output)
            self.assertNotIn('"data"', output)
            self.assertIn("Forwarded", output)
            self.assertIn("Session revoked", output)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)
            receiver.shutdown()
            receiver.server_close()
            thread.join(timeout=5)


@skipUnless(connection.vendor == "postgresql", "Row-lock concurrency requires PostgreSQL")
@override_settings(**SETTINGS)
class PostgreSQLLocalConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.project, self.source, self.control_token, self.token = fixture()
        self.base = f"/control/v1/projects/{self.project.pk}/local-sessions/"

    def api_client(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer " + self.token)
        return client

    def _request_during_lock(self, model, pk, path, body, invalidate):
        """Prove the request actually waited on the protected database row."""
        pids = Queue()

        def request():
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pids.put(cursor.fetchone()[0])
                return self.api_client().post(path, body, format="json").status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                model.objects.select_for_update().get(pk=pk)
                future = pool.submit(request)
                pid = pids.get(timeout=5)
                deadline = time.monotonic() + 5
                while True:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_stat_clear_snapshot()")
                        cursor.execute(
                            "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s", (pid,),
                        )
                        if cursor.fetchone() == ("Lock",):
                            break
                    self.assertLess(time.monotonic(), deadline, "request never reached row lock")
                    time.sleep(0.01)
                invalidate()
            return future.result(timeout=5)

    def test_create_rechecks_revoked_bearer_after_project_lock(self):
        status = self._request_during_lock(
            Project, self.project.pk, self.base, {"source_id": str(self.source.pk)},
            self.control_token.revoke,
        )
        self.assertEqual(status, 401)
        self.assertFalse(LocalForwardingSession.objects.exists())

    def test_poll_rechecks_expired_bearer_after_session_lock(self):
        session_id = self.api_client().post(
            self.base, {"source_id": str(self.source.pk)}, format="json",
        ).data["id"]
        session = LocalForwardingSession.objects.get(pk=session_id)
        original_seen = session.last_seen_at

        def expire():
            ControlToken.objects.filter(pk=self.control_token.pk).update(
                expires_at=timezone.now() - timedelta(seconds=1),
            )

        status = self._request_during_lock(
            LocalForwardingSession, session_id, f"{self.base}{session_id}/poll/",
            {"wait_seconds": 0}, expire,
        )
        self.assertEqual(status, 401)
        session.refresh_from_db()
        self.assertEqual(session.last_seen_at, original_seen)

    def test_ack_rechecks_membership_after_session_lock(self):
        session_id = self.api_client().post(
            self.base, {"source_id": str(self.source.pk)}, format="json",
        ).data["id"]
        with httpx.Client(
            transport=httpx.WSGITransport(
                app=__import__("config.wsgi", fromlist=["application"]).application,
            ),
            base_url="http://testserver",
            trust_env=False,
        ) as client:
            self.assertEqual(signed_post(client, self.source, "stale-ack").status_code, 200)
        offered = self.api_client().post(
            f"{self.base}{session_id}/poll/", {"wait_seconds": 0}, format="json",
        )
        event_id = offered.data["events"][0]["event"]["id"]

        def downgrade():
            AccountMembership.objects.filter(
                account_id=self.project.account_id, user_id=self.control_token.user_id,
            ).update(role=AccountMembership.Role.VIEWER)

        status = self._request_during_lock(
            LocalForwardingSession, session_id,
            f"{self.base}{session_id}/events/{event_id}/ack/", {}, downgrade,
        )
        self.assertEqual(status, 403)
        self.assertIsNone(LocalForwardingDelivery.objects.get(
            session_id=session_id, message_id=event_id,
        ).acknowledged_at)

    def test_simultaneous_session_creation_enforces_project_cap(self):
        barrier = threading.Barrier(6)

        def create(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return (
                    self.api_client()
                    .post(self.base, {"source_id": str(self.source.pk)}, format="json")
                    .status_code
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(create, range(6)))
        self.assertEqual(sorted(statuses), [201, 201, 201, 409, 409, 409])
        self.assertEqual(LocalForwardingSession.objects.count(), 3)

    def test_concurrent_verified_burst_to_multiple_sessions(self):
        # The existing production metering lock is on the subscription row.
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="free", status="active"
        )
        sessions = [
            self.api_client()
            .post(self.base, {"source_id": str(self.source.pk)}, format="json")
            .data["id"]
            for _ in range(2)
        ]

        def ingest(number):
            close_old_connections()
            try:
                with httpx.Client(
                    transport=httpx.WSGITransport(
                        app=__import__("config.wsgi", fromlist=["application"]).application
                    ),
                    base_url="http://testserver",
                    trust_env=False,
                ) as client:
                    return signed_post(client, self.source, number).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(ingest, range(20))), [200] * 20)
        for session in sessions:
            self.assertEqual(LocalForwardingDelivery.objects.filter(session_id=session).count(), 20)
        from apps.webhooks.models import UsageMonthly

        self.assertEqual(UsageMonthly.objects.get().events_ingested, 20)

    def test_cleanup_skips_a_locked_session_and_recovers_it_on_next_run(self):
        expired_at = timezone.now() - timedelta(seconds=1)
        locked, unlocked = [
            LocalForwardingSession.objects.create(
                source=self.source, control_token=self.control_token, expires_at=expired_at,
            )
            for _ in range(2)
        ]

        def prune():
            try:
                return prune_expired_sessions()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
            LocalForwardingSession.objects.select_for_update().get(pk=locked.pk)
            self.assertEqual(pool.submit(prune).result(timeout=5), 1)
            self.assertTrue(LocalForwardingSession.objects.filter(pk=locked.pk).exists())
            self.assertFalse(LocalForwardingSession.objects.filter(pk=unlocked.pk).exists())
        self.assertEqual(prune_expired_sessions(), 1)

    def test_simultaneous_short_polls_serialize_without_waiting(self):
        session = (
            self.api_client()
            .post(self.base, {"source_id": str(self.source.pk)}, format="json")
            .data["id"]
        )
        barrier = threading.Barrier(2)

        def poll(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return (
                    self.api_client()
                    .post(f"{self.base}{session}/poll/", {"wait_seconds": 0}, format="json")
                    .status_code
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(poll, range(2))), [200, 200])
