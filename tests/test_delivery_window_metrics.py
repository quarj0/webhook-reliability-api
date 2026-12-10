import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.utils import timezone
from rest_framework.test import APITestCase

from apps.webhooks.models import (
    Account,
    APIKey,
    DeliveryAttempt,
    Endpoint,
    Event,
    Project,
    UsageMonthly,
)


class DeliveryWindowMetricsTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Metrics Tenant", slug="metrics-tenant")
        self.project = Project.objects.create(
            account=account, name="Production", slug="production",
        )
        self.destination = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/hooks",
        )
        _, token = APIKey.issue(project=self.project, name="Metrics read")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        other = Account.objects.create(name="Other Metrics", slug="other-metrics")
        self.other_project = Project.objects.create(
            account=other, name="Production", slug="production",
        )
        self.other_destination = Endpoint.objects.create(
            project=self.other_project, name="Private", url="https://example.net/hooks",
        )

    def event(self, *, status, destination=None, attempts=0, age_days=0):
        entry = Event.objects.create(
            endpoint=destination or self.destination,
            event_type="test.event",
            payload={"private": "must-not-leak"},
            status=status,
            attempt_count=attempts,
        )
        if age_days:
            Event.objects.filter(pk=entry.pk).update(
                created_at=timezone.now() - timedelta(days=age_days),
            )
        return entry

    def test_requires_project_api_key(self):
        response = self.client.get("/api/v1/delivery-metrics/")
        self.assertEqual(response.status_code, 401)

    def test_empty_window_is_unambiguous(self):
        response = self.client.get("/api/v1/delivery-metrics/", **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["window"]["days"], 7)
        self.assertEqual(response.data["events"]["total"], 0)
        self.assertEqual(response.data["attempts"]["total"], 0)
        self.assertIsNone(response.data["events"]["terminal_success_rate"])
        self.assertIsNone(response.data["attempts"]["mean_duration_ms"])
        self.assertIsNone(response.data["attempts"]["mean_internal_pre_dispatch_ms"])
        self.assertIsNone(response.data["attempts"]["mean_receiver_response_ms"])
        self.assertEqual(response.data["attempts"]["with_receiver_response"], 0)

    def test_retries_do_not_increase_accepted_event_count(self):
        delivered = self.event(status=Event.Status.DELIVERED, attempts=3)
        failed = self.event(status=Event.Status.FAILED, attempts=1)
        self.event(status=Event.Status.PENDING)
        DeliveryAttempt.objects.create(
            event=delivered, attempt_number=1, status_code=500, duration_ms=100,
        )
        DeliveryAttempt.objects.create(
            event=delivered, attempt_number=2, status_code=429, duration_ms=300,
        )
        DeliveryAttempt.objects.create(
            event=delivered, attempt_number=3, status_code=200, duration_ms=200,
        )
        DeliveryAttempt.objects.create(
            event=failed, attempt_number=1, status_code=403, duration_ms=None,
        )

        response = self.client.get("/api/v1/delivery-metrics/?days=7", **self.auth)
        self.assertEqual(response.status_code, 200, response.data)
        events = response.data["events"]
        self.assertEqual(
            (events["total"], events["delivered"], events["failed"], events["pending"]),
            (3, 1, 1, 1),
        )
        self.assertEqual(events["recovered_after_retry"], 1)
        self.assertEqual(events["terminal_success_rate"], 50.0)
        attempts = response.data["attempts"]
        self.assertEqual(attempts["total"], 4)
        self.assertEqual(attempts["succeeded"], 1)
        self.assertEqual(attempts["not_succeeded"], 3)
        self.assertEqual(attempts["with_duration"], 3)
        self.assertEqual(attempts["mean_duration_ms"], 200.0)
        self.assertNotIn("private", str(response.data))
        self.assertNotIn("example.com", str(response.data))

    def test_reports_utc_acceptance_buckets_without_peer_events(self):
        now = datetime(2026, 12, 10, 12, 30, tzinfo=UTC)
        delivered = self.event(status=Event.Status.DELIVERED, attempts=2)
        pending = self.event(status=Event.Status.PENDING)
        peer = self.event(status=Event.Status.FAILED, destination=self.other_destination)
        Event.objects.filter(pk__in=[delivered.pk, pending.pk, peer.pk]).update(
            created_at=now - timedelta(hours=2),
        )
        with patch("apps.webhooks.metrics.timezone.now", return_value=now):
            for days, interval, bucket_count in ((1, "hour", 25), (7, "day", 8)):
                response = self.client.get(
                    "/api/v1/delivery-metrics/", {"days": days}, **self.auth,
                )
                self.assertEqual(response.status_code, 200)
                trend = response.data["trend"]
                self.assertEqual(trend["interval"], interval)
                self.assertEqual(len(trend["buckets"]), bucket_count)
                for field in ("total", "delivered", "failed", "pending"):
                    self.assertEqual(
                        sum(row[field] for row in trend["buckets"]),
                        response.data["events"][field],
                    )
                self.assertEqual(response.data["events"]["total"], 2)
                self.assertEqual(response.data["events"]["failed"], 0)
                self.assertEqual(response.data["events"]["recovered_after_retry"], 1)

    def test_http_200_with_recorded_transport_error_is_not_a_success(self):
        """A 2xx status with an interrupted response body is retried by the worker."""
        failed = self.event(status=Event.Status.FAILED, attempts=2)
        DeliveryAttempt.objects.create(
            event=failed, attempt_number=1, status_code=200,
            duration_ms=70, error="Receiver response stream timed out.",
        )
        DeliveryAttempt.objects.create(
            event=failed, attempt_number=2, status_code=200,
            duration_ms=80, error="Receiver response stream closed.",
        )
        response = self.client.get("/api/v1/delivery-metrics/", **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["events"]["failed"], 1)
        self.assertEqual(response.data["attempts"]["total"], 2)
        self.assertEqual(response.data["attempts"]["succeeded"], 0)
        self.assertEqual(response.data["attempts"]["not_succeeded"], 2)
        self.assertEqual(response.data["events"]["terminal_success_rate"], 0.0)

    def test_project_isolation_includes_attempt_aggregates(self):
        mine = self.event(status=Event.Status.DELIVERED, attempts=1)
        theirs = self.event(
            status=Event.Status.FAILED, destination=self.other_destination, attempts=2,
        )
        DeliveryAttempt.objects.create(
            event=mine, attempt_number=1, status_code=204, duration_ms=20,
            internal_pre_dispatch_ms=7, receiver_response_ms=15,
        )
        DeliveryAttempt.objects.create(
            event=theirs, attempt_number=1, status_code=500, duration_ms=999,
            internal_pre_dispatch_ms=999, receiver_response_ms=999,
        )
        response = self.client.get("/api/v1/delivery-metrics/", **self.auth)
        self.assertEqual(response.data["events"]["total"], 1)
        self.assertEqual(response.data["events"]["failed"], 0)
        self.assertEqual(response.data["attempts"]["total"], 1)
        self.assertEqual(response.data["attempts"]["mean_duration_ms"], 20.0)
        self.assertEqual(response.data["attempts"]["mean_internal_pre_dispatch_ms"], 7.0)
        self.assertEqual(response.data["attempts"]["mean_receiver_response_ms"], 15.0)
        self.assertEqual(response.data["attempts"]["with_receiver_response"], 1)
        self.assertEqual(response.data["project"], str(self.project.id))

    def test_window_filters_by_event_acceptance_not_attempt_timestamps(self):
        older = self.event(status=Event.Status.FAILED, attempts=1, age_days=9)
        current = self.event(status=Event.Status.DELIVERED, attempts=1, age_days=3)
        DeliveryAttempt.objects.create(
            event=older, attempt_number=1, status_code=500, duration_ms=900,
        )
        DeliveryAttempt.objects.create(
            event=current, attempt_number=1, status_code=200, duration_ms=50,
        )
        seven = self.client.get("/api/v1/delivery-metrics/?days=7", **self.auth)
        thirty = self.client.get("/api/v1/delivery-metrics/?days=30", **self.auth)
        self.assertEqual(seven.data["events"]["total"], 1)
        self.assertEqual(seven.data["attempts"]["total"], 1)
        self.assertEqual(thirty.data["events"]["total"], 2)
        self.assertEqual(thirty.data["attempts"]["total"], 2)

    def test_rejects_arbitrary_or_invalid_window_values(self):
        for value in ("0", "-1", "8", "999", "seven", "7.0", ""):
            response = self.client.get(
                "/api/v1/delivery-metrics/", {"days": value}, **self.auth,
            )
            self.assertEqual(response.status_code, 400, value)
            self.assertEqual(set(response.data), {"days"})

    def test_reads_do_not_change_event_usage_or_delivery_attempts(self):
        event = self.event(status=Event.Status.FAILED, attempts=1)
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=500)
        before = (Event.objects.count(), DeliveryAttempt.objects.count(),
                  UsageMonthly.objects.count())
        for _ in range(3):
            response = self.client.get("/api/v1/delivery-metrics/", **self.auth)
            self.assertEqual(response.status_code, 200)
        after = (Event.objects.count(), DeliveryAttempt.objects.count(),
                 UsageMonthly.objects.count())
        self.assertEqual(before, after)

    def test_queue_includes_old_work_and_distinguishes_due_from_scheduled_retries(self):
        now = timezone.now()
        old = self.event(status=Event.Status.PENDING)
        scheduled = self.event(status=Event.Status.PENDING)
        due = self.event(status=Event.Status.PENDING)
        active = self.event(status=Event.Status.DELIVERING)
        stale = self.event(status=Event.Status.DELIVERING)
        self.event(status=Event.Status.DELIVERED, age_days=90)
        self.event(
            status=Event.Status.PENDING, destination=self.other_destination, age_days=100
        )
        Event.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=40))
        Event.objects.filter(pk=scheduled.pk).update(next_attempt_at=now + timedelta(hours=1))
        Event.objects.filter(pk=due.pk).update(next_attempt_at=now - timedelta(seconds=120))
        Event.objects.filter(pk=active.pk).update(
            delivery_lease_id=uuid.uuid4(), delivery_lease_until=now + timedelta(seconds=45),
        )
        Event.objects.filter(pk=stale.pk).update(delivery_lease_until=now - timedelta(seconds=90))
        with patch("apps.webhooks.metrics.timezone.now", return_value=now):
            response = self.client.get("/api/v1/delivery-metrics/?days=1", **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["queue"], {
            "pending": 3, "due_pending": 2, "scheduled_pending": 1,
            "delivering": 2, "active_leases": 1, "expired_leases": 1,
            "blocked_credentials": 0,
            "oldest_pending_age_seconds": 40 * 86400.0,
            "oldest_due_wait_seconds": 40 * 86400.0,
            "oldest_expired_lease_age_seconds": 90.0,
        })
        self.assertIn("before the selected window", response.data["notes"]["queue_scope"])
        self.assertFalse(UsageMonthly.objects.exists())

    def test_missing_lease_is_recoverable_and_empty_queue_has_no_invented_ages(self):
        empty = self.client.get("/api/v1/delivery-metrics/", **self.auth).data["queue"]
        self.assertEqual(empty["expired_leases"], 0)
        self.assertIsNone(empty["oldest_pending_age_seconds"])
        self.assertIsNone(empty["oldest_due_wait_seconds"])
        self.assertIsNone(empty["oldest_expired_lease_age_seconds"])
        now = timezone.now()
        event = self.event(status=Event.Status.DELIVERING)
        Event.objects.filter(pk=event.pk).update(created_at=now - timedelta(seconds=180))
        with patch("apps.webhooks.metrics.timezone.now", return_value=now):
            queue = self.client.get("/api/v1/delivery-metrics/", **self.auth).data["queue"]
        self.assertEqual(queue["active_leases"], 0)
        self.assertEqual(queue["expired_leases"], 1)
        self.assertEqual(queue["oldest_expired_lease_age_seconds"], 180.0)
