"""Exercise real row locks and uniqueness constraints on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from threading import Event as ThreadEvent
from unittest import skipUnless
from unittest.mock import Mock, patch

from celery.exceptions import Retry
from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota


@skipUnless(connection.vendor == "postgresql", "Requires real PostgreSQL row locks")
class PostgresReliabilityTests(TransactionTestCase):
    def setUp(self):
        account = Account.objects.create(name="Concurrency", slug="concurrency")
        self.project = Project.objects.create(
            account=account, name="Test", slug="test", monthly_event_quota=2
        )
        _, self.key = APIKey.issue(project=self.project, name="Test")
        self.targets = [
            Endpoint.objects.create(
                project=self.project, name=f"Target {i}", url="https://example.com/hooks"
            )
            for i in range(2)
        ]

    def concurrent_posts(self, path, body):
        ready = Barrier(4)

        def submit():
            try:
                ready.wait(timeout=10)
                result = APIClient().post(
                    path, body, format="json",
                    HTTP_AUTHORIZATION=f"Bearer {self.key}",
                    HTTP_IDEMPOTENCY_KEY="same-concurrent-request",
                )
                return result.status_code, result.data
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(lambda _: submit(), range(4)))

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_concurrent_duplicate_ingestion_charges_and_publishes_once(self, publish):
        results = self.concurrent_posts("/api/v1/events/", {
            "endpoint": str(self.targets[0].pk), "event_type": "test",
            "payload": {"reference": "concurrent-1"},
        })
        self.assertEqual(sorted(code for code, _ in results), [200, 200, 200, 201])
        self.assertEqual(len({body["id"] for _, body in results}), 1)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        publish.assert_called_once()

    @patch("apps.webhooks.fanout.deliver_event.delay")
    def test_concurrent_fanout_consumes_exact_quota_once(self, publish):
        results = self.concurrent_posts("/api/v1/events/fanout/", {
            "endpoints": [str(target.pk) for target in self.targets],
            "event_type": "test", "payload": {"reference": "concurrent-2"},
        })
        self.assertEqual(sorted(code for code, _ in results), [200, 200, 200, 201])
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 2)
        self.assertEqual(publish.call_count, 2)
        self.assertTrue(all(body["routed"] == 2 for _, body in results))

    @patch("apps.webhooks.fanout.deliver_event.delay")
    def test_single_ingestion_can_commit_while_fanout_waits_for_quota(self, publish):
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=3)
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="free", status="active"
        )
        single_has_quota = ThreadEvent()
        fanout_requests_quota = ThreadEvent()

        def hold_single_quota(project):
            usage = consume_event_quota(project)
            single_has_quota.set()
            self.assertTrue(fanout_requests_quota.wait(timeout=5))
            return usage

        def request_fanout_quota(project):
            fanout_requests_quota.set()
            return consume_event_quota(project)

        def submit(path, body, key):
            try:
                response = APIClient().post(
                    path, {**body, "event_type": "test", "payload": {}}, format="json",
                    HTTP_AUTHORIZATION=f"Bearer {self.key}",
                    HTTP_IDEMPOTENCY_KEY=key,
                )
                return response.status_code
            finally:
                connections.close_all()

        with (
            patch("apps.webhooks.views.consume_event_quota", side_effect=hold_single_quota),
            patch("apps.webhooks.fanout.consume_event_quota", side_effect=request_fanout_quota),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            single = pool.submit(
                submit, "/api/v1/events/", {"endpoint": str(self.targets[0].pk)}, "single"
            )
            self.assertTrue(single_has_quota.wait(timeout=5))
            fanout = pool.submit(
                submit, "/api/v1/events/fanout/",
                {"endpoints": [str(target.pk) for target in self.targets]}, "multiple",
            )
            self.assertEqual(single.result(timeout=10), 201)
            self.assertEqual(fanout.result(timeout=10), 201)

        self.assertEqual(UsageMonthly.objects.get().events_ingested, 3)
        self.assertEqual(Event.objects.count(), 3)
        self.assertEqual(publish.call_count, 3)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_second_worker_cannot_send_while_first_holds_a_live_lease(self, stream, validate):
        event = Event.objects.create(
            endpoint=self.targets[0], event_type="test", payload={"reference": "lease"}
        )
        sending = ThreadEvent()
        release = ThreadEvent()
        response = Mock(status_code=200, headers={})

        def response_body():
            sending.set()
            if not release.wait(timeout=10):
                raise AssertionError("Test did not release the first receiver")
            yield b"ok"

        response.iter_bytes.side_effect = response_body
        stream.return_value.__enter__.return_value = response

        def first_worker():
            try:
                deliver_event.run(str(event.pk))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(first_worker)
            try:
                self.assertTrue(sending.wait(timeout=10))
                with (
                    patch.object(deliver_event, "retry", side_effect=Retry()),
                    self.assertRaises(Retry),
                ):
                    deliver_event.run(str(event.pk))
            finally:
                release.set()
            first.result(timeout=10)

        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.DELIVERED)
        self.assertEqual(event.attempt_count, 1)
        self.assertEqual(event.attempts.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().delivery_attempts, 1)
        stream.assert_called_once()
