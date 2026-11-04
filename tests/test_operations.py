from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.webhooks.models import Account, Endpoint, Event, Project


class OperationalTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(
            account=account,
            name="Production",
            slug="production",
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Example",
            url="https://example.com/webhooks",
        )

    def test_liveness_and_readiness(self):
        health = self.client.get("/health/")
        ready = self.client.get("/ready/")

        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok"})
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.json()["status"], "ready")
        self.assertTrue(ready.json()["checks"]["database"])
        self.assertTrue(ready.json()["checks"]["cache"])

    def test_schema_route_is_not_public(self):
        # OpenAPI is generated for CI from the management command, not
        # served to visitors. Our custom docs page is the public reference.
        response = self.client.get("/schema/")
        self.assertEqual(response.status_code, 404)

    def test_prune_command_only_deletes_old_terminal_events(self):
        old_terminal = Event.objects.create(
            endpoint=self.endpoint,
            event_type="old.delivered",
            payload={},
            status=Event.Status.DELIVERED,
        )
        old_pending = Event.objects.create(
            endpoint=self.endpoint,
            event_type="old.pending",
            payload={},
            status=Event.Status.PENDING,
        )
        old_date = timezone.now() - timedelta(days=60)
        Event.objects.filter(id__in=[old_terminal.id, old_pending.id]).update(
            created_at=old_date
        )

        dry_run_output = StringIO()
        call_command("prune_webhook_data", days=30, dry_run=True, stdout=dry_run_output)
        self.assertIn("Would delete 1 terminal event", dry_run_output.getvalue())
        self.assertTrue(Event.objects.filter(id=old_terminal.id).exists())

        call_command("prune_webhook_data", days=30, stdout=StringIO())

        self.assertFalse(Event.objects.filter(id=old_terminal.id).exists())
        self.assertTrue(Event.objects.filter(id=old_pending.id).exists())
