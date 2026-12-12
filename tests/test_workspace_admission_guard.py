"""A stale project cannot admit events after the persisted workspace is disabled."""
from django.test import TestCase
from rest_framework.exceptions import PermissionDenied

from apps.projects.creation import create_project
from apps.webhooks.models import Account, UsageMonthly
from apps.webhooks.usage import consume_event_quota


class WorkspaceAdmissionGuardTests(TestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Guard sample", slug="guard-sample")
        self.project = create_project(account_id=self.workspace.pk, name="Sample", slug="sample")

    def test_inactive_workspace_rejects_admission_before_creating_usage(self):
        self.assertTrue(self.project.account.is_active)
        Account.objects.filter(pk=self.workspace.pk).update(is_active=False)
        # A request that has already authenticated could still hold this object.
        self.assertTrue(self.project.account.is_active)

        with self.assertRaises(PermissionDenied) as rejected:
            consume_event_quota(self.project)
        self.assertEqual(rejected.exception.status_code, 403)
        self.assertEqual(rejected.exception.detail["code"], "WORKSPACE_INACTIVE")
        self.assertFalse(UsageMonthly.objects.filter(project_id=self.project.pk).exists())

    def test_disabling_workspace_does_not_reset_earlier_usage(self):
        consume_event_quota(self.project)
        queryset = Account.objects.filter(pk=self.workspace.pk)
        queryset.update(is_active=False)
        with self.assertRaises(PermissionDenied):
            consume_event_quota(self.project)

        # Only simulate an authorized lifecycle transition; there is no restore API.
        queryset.update(is_active=True)
        usage = consume_event_quota(self.project)
        self.assertEqual((usage.events_ingested, usage.monthly_plan_events), (2, 2))
