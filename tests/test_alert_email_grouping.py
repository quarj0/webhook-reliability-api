"""Check grouping through terminal alert admission without calling a mail provider."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.alerts.issues import EMAIL_ISSUE_WINDOW
from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertPreference,
    FailureAlertRateWindow,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
    ProjectAlertPolicy,
)
from apps.alerts.tasks import queue_failure
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


@override_settings(
    HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
    HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR=None,
    HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR=None,
    HOOKSTRIDE_SLACK_ALERT_PLANS=("team",),
    WEBHOOK_EGRESS_PROXY="http://proxy.invalid:3128",
    WEBHOOK_INGRESS_ENCRYPTION_KEY="a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s=",
)
class AlertEmailGroupingTests(TransactionTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            username="grouping@example.net", email="grouping@example.net",
        )
        account = Account.objects.create(name="Grouping", slug="grouping")
        self.project = Project.objects.create(account=account, name="Alerts", slug="alerts")
        ProjectSubscription.objects.update_or_create(
            project=self.project, defaults={"provider": "direct", "plan_code": "team"},
        )
        AccountMembership.objects.create(
            account=account, user=self.owner, role=AccountMembership.Role.OWNER,
        )
        self.endpoint = self.make_endpoint("first")
        FailureAlertPreference.objects.create(project=self.project, owner=self.owner, enabled=True)
        ProjectAlertPolicy.objects.create(project=self.project, included_per_hour=5)
        self.send = self.enterContext(patch("apps.alerts.tasks._send_email"))
        self.external = self.enterContext(patch("apps.alerts.fanout_worker.send_configured_external"))

    def tearDown(self):
        self.send.assert_not_called()
        self.external.assert_not_called()

    def make_endpoint(self, name):
        return Endpoint.objects.create(
            project=self.project, name=name, url=f"https://{name}.example.net/",
        )

    def failure(self, *, endpoint=None, status=503):
        event = Event.objects.create(
            endpoint=endpoint or self.endpoint, event_type="tests.failure", payload={},
            status=Event.Status.FAILED, terminal_http_failure_status=status,
        )
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=status)
        return event

    def status(self, event):
        return FailureAlertOutbox.objects.get(event=event).status

    def test_first_notice_distinct_failures_and_recovered_episode(self):
        first = self.failure()
        repeat = self.failure()
        unrelated = self.failure(endpoint=self.make_endpoint("other"))
        other_status = self.failure(status=502)
        for event in (first, repeat, unrelated, other_status):
            self.assertTrue(queue_failure(event.pk))
        self.assertFalse(queue_failure(repeat.pk))
        self.assertEqual(self.status(repeat), "suppressed")
        self.assertEqual(self.status(first), "pending")
        self.assertEqual(self.status(unrelated), "pending")
        self.assertEqual(self.status(other_status), "pending")
        Event.objects.create(
            endpoint=self.endpoint, event_type="tests.recovered", payload={},
            status=Event.Status.DELIVERED, delivered_at=timezone.now(),
        )
        new_episode, new_repeat = self.failure(), self.failure()
        self.assertTrue(queue_failure(new_episode.pk))
        self.assertTrue(queue_failure(new_repeat.pk))
        self.assertEqual(self.status(new_episode), "pending")
        self.assertEqual(self.status(new_repeat), "suppressed")
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 4)

    def test_window_and_destination_edit_open_a_new_episode(self):
        first = self.failure()
        self.assertTrue(queue_failure(first.pk))
        FailureAlertOutbox.objects.filter(event=first).update(
            created_at=timezone.now() - EMAIL_ISSUE_WINDOW - timedelta(seconds=1),
        )
        second = self.failure()
        self.assertTrue(queue_failure(second.pk))
        self.assertEqual(self.status(second), "pending")
        self.endpoint.name = "Renamed"
        self.endpoint.save(update_fields=["name", "updated_at"])
        third = self.failure()
        self.assertTrue(queue_failure(third.pk))
        self.assertEqual(self.status(third), "pending")

    def test_fanout_only_groups_email_and_preserves_channel_revision(self):
        ProjectAlertChannelMode.objects.create(project=self.project)
        mail = ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="email", enabled=True,
        )
        ProjectAlertChannel.objects.create(
            project=self.project, owner=self.owner, kind="slack", enabled=True,
            ciphertext="unused-in-admission",
        )
        first, repeat = self.failure(), self.failure()
        self.assertTrue(queue_failure(first.pk))
        self.assertTrue(queue_failure(repeat.pk))
        deliveries = AlertChannelDelivery.objects.filter(failure__event=repeat)
        self.assertEqual(list(deliveries.values_list("channel_kind", flat=True)), ["slack"])
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 2)
        mail.revision = uuid4()
        mail.save(update_fields=["revision"])
        new_revision = self.failure()
        self.assertTrue(queue_failure(new_revision.pk))
        self.assertTrue(AlertChannelDelivery.objects.filter(
            failure__event=new_revision, channel_kind="email", channel_revision=mail.revision,
        ).exists())

    def test_unknown_transport_failure_remains_ungrouped(self):
        first, second = self.failure(status=None), self.failure(status=None)
        self.assertTrue(queue_failure(first.pk))
        self.assertTrue(queue_failure(second.pk))
        self.assertEqual(self.status(first), "pending")
        self.assertEqual(self.status(second), "pending")
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 2)

    def test_concurrent_admission_and_retry_reserve_one_email(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks.")
        first, second = self.failure(), self.failure()
        barrier = Barrier(2)

        def enqueue(event_id):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return queue_failure(event_id)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = [pool.submit(enqueue, event.pk) for event in (first, second)]
            self.assertTrue(a.result(timeout=15))
            self.assertTrue(b.result(timeout=15))
        self.assertFalse(queue_failure(first.pk))
        self.assertFalse(queue_failure(second.pk))
        self.assertCountEqual([self.status(first), self.status(second)], ["pending", "suppressed"])
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 1)
