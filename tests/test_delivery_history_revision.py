from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Account, Project, UsageMonthly
from apps.webhooks.usage import record_delivery_attempt, record_terminal_event


class DeliveryHistoryRevisionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("revision-fixture")
        self.account = Account.objects.create(name="Revision", slug="revision")
        self.member = AccountMembership.objects.create(
            account=self.account, user=self.user, role=AccountMembership.Role.VIEWER,
        )
        self.project = Project.objects.create(account=self.account, name="Dev", slug="dev",
                                              django_admission_epoch=uuid4())
        foreign = Account.objects.create(name="Foreign", slug="foreign")
        self.other = Project.objects.create(account=foreign, name="Foreign", slug="foreign",
                                            django_admission_epoch=uuid4())
        self.token, raw = ControlToken.issue(user=self.user, name="Fixture",
                                             expires_at=timezone.now()+timedelta(minutes=5))
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")

    def path(self, project):
        return f"/control/v2/projects/{project.pk}/events/revision/"

    def test_scope_revalidation_and_opaque_receipt(self):
        payload = {"project": str(self.project.pk), "revision": "a"*64}
        with patch("apps.events.go_history._read_v3", return_value=payload) as read:
            self.assertEqual(APIClient().get(self.path(self.project)).status_code, 401)
            self.assertEqual(self.client.get(self.path(self.other)).status_code, 404)
            legacy = self.path(self.project).replace("/v2/", "/v1/")
            self.assertEqual(self.client.get(legacy).status_code, 404)
            self.assertEqual(self.client.get(self.path(self.project)+"?cursor=1").status_code, 400)
            read.assert_not_called()
            result = self.client.get(self.path(self.project))
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data, payload)
            self.assertEqual(result["Cache-Control"], "private, no-store")
            read.assert_called_once_with(self.project, "delivery-history-revision/", {})
            self.member.is_active = False
            self.member.save(update_fields=["is_active"])
            self.assertEqual(self.client.get(self.path(self.project)).status_code, 404)
            self.member.is_active = True
            self.member.save(update_fields=["is_active"])
            ControlToken.objects.filter(pk=self.token.pk).update(revoked_at=timezone.now())
            self.assertEqual(self.client.get(self.path(self.project)).status_code, 401)
            self.assertEqual(read.call_count, 1)

    def test_bad_go_receipts_fail_closed(self):
        for payload in ({"project": str(self.other.pk), "revision": "a"*64},
                        {"project": str(self.project.pk), "revision": "a"*64, "payload": "secret"},
                        {"project": str(self.project.pk), "revision": "invalid"}):
            with patch("apps.events.go_history._read_v3", return_value=payload):
                self.assertEqual(self.client.get(self.path(self.project)).status_code, 503)

    def test_django_deliveries_invalidate_only_the_current_project(self):
        project = Project.objects.create(
            account=self.account, name="Uncommissioned", slug="uncommissioned",
        )
        with patch("apps.events.go_history._read_v3") as read:
            def current():
                response = self.client.get(self.path(project))
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(set(response.data), {"project", "revision"})
                self.assertEqual(response.data["project"], str(project.pk))
                return response.data["revision"]

            first = current()
            record_delivery_attempt(self.other.pk)
            self.assertEqual(current(), first)
            UsageMonthly.objects.create(
                project=project,
                period_start=timezone.localdate().replace(day=1),
                events_ingested=1,
            )
            queued = current()
            self.assertNotEqual(queued, first)
            record_delivery_attempt(project.pk)
            attempted = current()
            self.assertNotEqual(attempted, queued)
            record_terminal_event(project.pk, delivered=True)
            self.assertNotEqual(current(), attempted)
            read.assert_not_called()

    def test_persisted_testing_scope_never_reads_go(self):
        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("Requires rollback-only PostgreSQL environment fixture.")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("ALTER TABLE webhooks_project DROP CONSTRAINT "
                           "wh_project_environment_production_only")
        Project.objects.filter(pk=self.project.pk).update(environment=Project.Environment.TESTING)
        with patch("apps.events.go_history._read_v3") as read:
            self.assertEqual(self.client.get(self.path(self.project)).status_code, 404)
            read.assert_not_called()
