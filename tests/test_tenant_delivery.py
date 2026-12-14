from unittest.mock import patch

from django.test import TestCase

from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.tasks import deliver_event


class DisabledTenantDeliveryTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(
            account=self.account,
            name="Production",
            slug="production",
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Example",
            url="https://example.com/webhooks",
        )

    def make_event(self):
        return Event.objects.create(
            endpoint=self.endpoint,
            event_type="payment.completed",
            payload={"payment_id": "pay_123"},
        )

    @patch("apps.webhooks.tasks.stream_delivery")
    def test_disabled_project_stops_queued_delivery(self, stream):
        event = self.make_event()
        self.project.is_active = False
        self.project.save(update_fields=["is_active"])

        deliver_event.run(str(event.id))

        event.refresh_from_db()
        usage = UsageMonthly.objects.get(project=self.project)
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertEqual(event.last_error, "Project is disabled.")
        self.assertEqual(event.attempt_count, 0)
        self.assertEqual(event.attempts.count(), 0)
        self.assertEqual(usage.events_failed, 1)
        stream.assert_not_called()

    @patch("apps.webhooks.tasks.stream_delivery")
    def test_disabled_account_stops_queued_delivery(self, stream):
        event = self.make_event()
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])

        deliver_event.run(str(event.id))

        event.refresh_from_db()
        usage = UsageMonthly.objects.get(project=self.project)
        self.assertEqual(event.status, Event.Status.FAILED)
        self.assertEqual(event.last_error, "Account is disabled.")
        self.assertEqual(event.attempt_count, 0)
        self.assertEqual(event.attempts.count(), 0)
        self.assertEqual(usage.events_failed, 1)
        stream.assert_not_called()
