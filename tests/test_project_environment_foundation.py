"""Initial environment migration must not open an unisolated Testing path."""

from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.webhooks.models import Account, Project


class ProjectEnvironmentFoundationTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Environment owner", slug="environment-owner")

    def test_existing_creation_defaults_to_production(self):
        project = Project.objects.create(account=self.account, name="Legacy", slug="legacy")
        project.refresh_from_db()
        self.assertEqual(project.environment, Project.Environment.PRODUCTION)
        self.assertEqual(
            Project._meta.get_field("environment").db_default,
            Project.Environment.PRODUCTION,
        )

    def test_testing_cannot_be_created_before_cross_stack_activation(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Project.objects.create(
                account=self.account,
                name="Testing",
                slug="testing",
                environment=Project.Environment.TESTING,
            )
        self.assertFalse(Project.objects.filter(account=self.account).exists())

    def test_environment_cannot_be_changed_or_set_to_unknown_value(self):
        project = Project.objects.create(account=self.account, name="Existing", slug="existing")
        original_id = project.pk
        for value in (Project.Environment.TESTING, "unknown"):
            with self.subTest(value=value):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Project.objects.filter(pk=original_id).update(environment=value)
        project.refresh_from_db()
        self.assertEqual(project.pk, original_id)
        self.assertEqual(project.environment, Project.Environment.PRODUCTION)
