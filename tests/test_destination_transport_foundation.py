"""HTTP remains compatible while polling is being implemented."""

from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase

from apps.billing.plan_policy import polling_consumer_group_limit
from apps.webhooks.models import Account, Endpoint, Project


class PollingPlanPolicyTests(SimpleTestCase):
    def test_approved_group_limits(self):
        for plan, expected in (
            ("free", 1), ("flex", 3), ("team", 10), ("enterprise", 0), ("unknown", 0),
        ):
            with self.subTest(plan=plan):
                self.assertEqual(polling_consumer_group_limit(plan), expected)


class DestinationTransportFoundationTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Transport", slug="transport")
        self.project = Project.objects.create(account=account, name="Project", slug="project")

    def test_legacy_http_creation_and_database_default(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/webhook",
        )
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.transport, Endpoint.Transport.HTTP)
        self.assertEqual(Endpoint._meta.get_field("transport").db_default, "http")

    def test_unsupported_transport_cannot_be_inserted_or_updated(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/webhook",
        )
        for transport in ("polling", "unknown"):
            with self.subTest(transport=transport):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Endpoint.objects.create(
                        project=self.project, name="Rejected", url="https://example.com/webhook",
                        transport=transport,
                    )
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Endpoint.objects.filter(pk=endpoint.pk).update(transport=transport)
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.transport, Endpoint.Transport.HTTP)
