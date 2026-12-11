"""Exercise real row locks and uniqueness constraints on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from threading import Event as ThreadEvent
from unittest import skipUnless
from unittest.mock import Mock, patch

from celery.exceptions import Retry
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import deliver_event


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

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_locked_workspace_returns_retryable_overload_without_charging(self, publish):
        body = {
            "endpoint": str(self.targets[0].pk), "event_type": "test",
            "payload": {"reference": "bounded-lock"},
        }

        def submit(key):
            try:
                headers = {"HTTP_AUTHORIZATION": f"Bearer {self.key}"}
                if key:
                    headers["HTTP_IDEMPOTENCY_KEY"] = key
                return APIClient().post("/api/v1/events/", body, format="json", **headers)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Account.objects.select_for_update(no_key=True).get(pk=self.project.account_id)
                for key in (None, "retry-bounded-lock"):
                    result = pool.submit(submit, key).result(timeout=5)
                    self.assertEqual(result.status_code, 503, result.data)
                    self.assertEqual(result.data["code"], "INTAKE_TEMPORARILY_BUSY")
                    self.assertEqual(result["Retry-After"], "1")
                self.assertFalse(Event.objects.exists())
                self.assertFalse(UsageMonthly.objects.exists())
                publish.assert_not_called()
            result = pool.submit(submit, "retry-bounded-lock").result(timeout=5)
            self.assertEqual(result.status_code, 201, result.data)
            duplicate = pool.submit(submit, "retry-bounded-lock").result(timeout=5)
            self.assertEqual(duplicate.status_code, 200, duplicate.data)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        publish.assert_called_once()

    @patch("apps.webhooks.views.deliver_event.delay")
    def test_locked_usage_rolls_back_events_but_does_not_block_other_workspace(self, publish):
        from apps.webhooks.usage import current_period_start

        usage = UsageMonthly.objects.create(
            project=self.project, period_start=current_period_start()
        )
        other = Project.objects.create(
            account=Account.objects.create(name="Quiet", slug="quiet"),
            name="Quiet", slug="quiet", monthly_event_quota=2,
        )
        _, other_key = APIKey.issue(project=other, name="Quiet")
        other_target = Endpoint.objects.create(
            project=other, name="Quiet", url="https://example.com/hooks"
        )
        source = Event.objects.create(
            endpoint=self.targets[0], event_type="test",
            payload={"reference": "source"}, status=Event.Status.DELIVERED,
        )

        def submit(path, body, key, receipt):
            try:
                return APIClient().post(
                    path, body, format="json", HTTP_AUTHORIZATION=f"Bearer {key}",
                    HTTP_IDEMPOTENCY_KEY=receipt,
                )
            finally:
                connections.close_all()

        single = {"endpoint": str(self.targets[0].pk), "event_type": "test",
                  "payload": {"reference": "usage-lock"}}
        fanout = {"endpoints": [str(t.pk) for t in self.targets], "event_type": "test",
                  "payload": {"reference": "fanout-lock"}}
        paths = [
            ("/api/v1/events/", single, "single"),
            ("/api/v1/events/fanout/", fanout, "fanout"),
            (f"/api/v1/events/{source.pk}/replay/", {}, "replay"),
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                UsageMonthly.objects.select_for_update().get(pk=usage.pk)
                first = pool.submit(submit, paths[0][0], paths[0][1], self.key, paths[0][2])
                quiet = pool.submit(submit, "/api/v1/events/", {
                    "endpoint": str(other_target.pk), "event_type": "test",
                    "payload": {"reference": "quiet"},
                }, other_key, "quiet")
                self.assertEqual(quiet.result(timeout=5).status_code, 201)
                results = [first.result(timeout=5)]
                for path, body, key in paths[1:]:
                    results.append(pool.submit(submit, path, body, self.key, key).result(timeout=5))
                for result in results:
                    self.assertEqual(result.status_code, 503, result.data)
                    self.assertEqual(result.data["code"], "INTAKE_TEMPORARILY_BUSY")
                    self.assertEqual(result["Retry-After"], "1")
                self.assertEqual(Event.objects.filter(endpoint__project=self.project).count(), 1)
                usage.refresh_from_db()
                self.assertEqual(usage.events_ingested, 0)
                self.assertEqual(UsageMonthly.objects.get(project=other).events_ingested, 1)
                publish.assert_called_once()
            retry = pool.submit(
                submit, paths[0][0], paths[0][1], self.key, paths[0][2]
            ).result(timeout=5)
            self.assertEqual(retry.status_code, 201, retry.data)
        usage.refresh_from_db()
        self.assertEqual(usage.events_ingested, 1)
        self.assertEqual(Event.objects.filter(endpoint__project=self.project).count(), 2)
        self.assertEqual(publish.call_count, 2)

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
