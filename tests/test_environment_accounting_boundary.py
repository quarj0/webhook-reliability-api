"""Production accounting must never serve an unsupported execution environment."""

from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase
from rest_framework.exceptions import PermissionDenied

from apps.projects.environments import require_production_accounting
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Project
from apps.webhooks.usage import consume_event_quota


class EnvironmentAccountingBoundaryTests(SimpleTestCase):
    def test_production_is_supported_by_legacy_accounting(self):
        require_production_accounting(
            SimpleNamespace(environment=Project.Environment.PRODUCTION),
        )

    def test_unsupported_environment_is_rejected_before_balance_queries(self):
        for environment in (Project.Environment.TESTING, "unknown"):
            project = SimpleNamespace(environment=environment)
            with self.subTest(environment=environment), self.assertRaises(PermissionDenied) as ctx:
                usage_snapshot(project)
            self.assertEqual(
                ctx.exception.detail["code"], "PROJECT_ENVIRONMENT_ACCOUNTING_UNAVAILABLE",
            )


class EnvironmentAccountingAdmissionTests(TestCase):
    def test_testing_admission_rejected_before_production_authority(self):
        project = SimpleNamespace(environment=Project.Environment.TESTING)
        with self.assertRaises(PermissionDenied) as ctx:
            consume_event_quota(project)
        self.assertEqual(
            ctx.exception.detail["code"], "PROJECT_ENVIRONMENT_ACCOUNTING_UNAVAILABLE",
        )
