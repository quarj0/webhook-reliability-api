"""HTTP remains compatible while polling is being implemented."""

from uuid import uuid4

from django.db import IntegrityError, connection, transaction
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
                with self.assertRaises(ValueError), transaction.atomic():
                    Endpoint.objects.filter(pk=endpoint.pk).update(transport=transport)
                pk = endpoint.pk.hex if connection.vendor == "sqlite" else endpoint.pk
                with (
                    self.assertRaises(IntegrityError), transaction.atomic(),
                    connection.cursor() as cursor,
                ):
                    cursor.execute("UPDATE webhooks_endpoint SET transport=%s WHERE id=%s",
                                   (transport, pk))
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.transport, Endpoint.Transport.HTTP)

    def test_commissioned_polling_has_no_http_credentials_and_cannot_change_transport(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        pull = Endpoint.objects.create(
            project=self.project, name="Pull", url="", transport=Endpoint.Transport.POLLING,
            auto_replay_epoch=None, auto_replay_preference=False,
        )
        self.assertEqual(pull.signing_secret_ciphertext, "")
        self.assertEqual(pull.standard_signing_secret_ciphertext, "")
        self.assertFalse(pull.auto_replay_enabled)
        with self.assertRaises(ValueError):
            _ = pull.signing_secret
        if connection.vendor == "postgresql":
            with (
                self.assertRaises(IntegrityError), transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute("UPDATE webhooks_endpoint SET transport='http' WHERE id=%s",
                               (pull.pk,))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Endpoint.objects.filter(pk=pull.pk).update(url="https://example.com")
