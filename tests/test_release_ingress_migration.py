"""Disposable PostgreSQL rehearsal of the production ingress schema transition."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings

from apps.ingress.models import IncomingSource
from apps.webhooks.models import Account, Endpoint, Project

BEFORE = ("ingress", "0005_localforwardingsession_localforwardingdelivery")
AFTER = ("ingress", "0006_typed_route_legacy_fence")


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps.get_model("ingress", "EventRoute")


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class IngressMigrationRehearsal(TransactionTestCase):
    def test_old_rows_survive_upgrade_and_guarded_rollback(self):
        if connection.vendor != "postgresql":
            self.skipTest("Release rehearsal requires the disposable PostgreSQL job")

        workspace = Account.objects.create(name="Release rehearsal", slug="release-rehearsal")
        project = Project.objects.create(account=workspace, name="Fixtures", slug="fixtures")
        source = IncomingSource.objects.create(
            project=project, name="Source", provider="custom", routing="rules",
            signing_secret="fixture-inbound-secret",
        )
        endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://receiver.example.test/webhook",
        )

        try:
            legacy = migrate(BEFORE)
            old_id = legacy.objects.create(
                source_id=source.pk, endpoint_id=endpoint.pk, event_pattern="order.*",
            ).pk
            current = migrate(AFTER)
            old = current.objects.get(pk=old_id)
            self.assertEqual(
                (old.event_pattern, old.conditions, old.condition_pattern, old.condition_signature),
                ("order.*", {}, "", ""),
            )
            typed = current.objects.create(
                source_id=source.pk, endpoint_id=endpoint.pk, event_pattern="",
                condition_pattern="order.*", condition_signature="fixture-signature",
                conditions={"mode": "all", "rules": [{"path": "data.paid", "op": "eq", "value": True}]},
            )
            with self.assertRaisesRegex(RuntimeError, "Remove or export typed routes"):
                migrate(BEFORE)
            self.assertTrue(current.objects.filter(pk=typed.pk).exists())
            self.assertEqual(current.objects.get(pk=old_id).event_pattern, "order.*")

            # Only the disposable fixture is removed. Runtime rollback should retain
            # the compatible schema, never delete customer rules to reverse it.
            typed.delete()
            legacy = migrate(BEFORE)
            self.assertEqual(legacy.objects.get(pk=old_id).event_pattern, "order.*")
            self.assertEqual(migrate(AFTER).objects.get(pk=old_id).conditions, {})
        finally:
            migrate(AFTER)
