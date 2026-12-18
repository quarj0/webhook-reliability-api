from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_inbound_sync import seal_managed_source_projection
from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Project


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class SourceLifecycleTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="lifecycle@example.test", email="lifecycle@example.test",
        )
        account = Account.objects.create(name="Lifecycle", slug="lifecycle")
        self.member = AccountMembership.objects.create(
            account=account, user=user, role=AccountMembership.Role.DEVELOPER,
        )
        self.project = Project.objects.create(account=account, name="Sources", slug="sources")
        other = Account.objects.create(name="Other", slug="lifecycle-other")
        self.other = Project.objects.create(account=other, name="Other", slug="other")
        self.source = self.create_source(self.project)
        self.client = APIClient()
        _, token = ControlToken.issue(
            user=user, name="Dashboard session", expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def create_source(self, project, **extra):
        return IncomingSource.objects.create(
            project=project, name="Source", provider="custom",
            signing_secret="fixture-only-secret-12345678901234", **extra,
        )

    def path(self, source, project=None):
        project = project or self.project
        return f"/control/v2/projects/{project.pk}/incoming/sources/{source.pk}/lifecycle/"

    def test_legacy_pause_resume_delete_cascades_only_configuration(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com",
        )
        route = EventRoute.objects.create(source=self.source, endpoint=endpoint)
        path = self.path(self.source)
        self.assertEqual(self.client.delete(path).status_code, 409)
        paused = self.client.patch(path, {"is_active": False}, format="json")
        self.assertEqual(paused.status_code, 200, paused.data)
        self.assertEqual(paused.data["state"], "paused")
        active = self.client.patch(path, {"is_active": True}, format="json")
        self.assertEqual(active.status_code, 200, active.data)
        self.assertEqual(active.data["state"], "active")
        self.client.patch(path, {"is_active": False}, format="json")
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertFalse(EventRoute.objects.filter(pk=route.pk).exists())
        self.assertTrue(Endpoint.objects.filter(pk=endpoint.pk).exists())

    def test_scope_and_role_are_enforced(self):
        source = self.create_source(self.other)
        self.assertEqual(self.client.get(self.path(source)).status_code, 404)
        self.assertEqual(self.client.delete(self.path(source, self.other)).status_code, 404)
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        path = self.path(self.source)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(
            self.client.patch(path, {"is_active": False}, format="json").status_code, 403,
        )
        self.assertEqual(self.client.delete(path).status_code, 403)

    def test_go_pause_needs_exact_revision_and_never_deletes_retained_history(self):
        managed = self.create_source(self.project, go_managed=True)
        path = self.path(managed)
        response_data = {
            "project": str(self.project.pk), "source": str(managed.pk),
            "revision": managed.updated_at.isoformat(), "published": True,
            "paused": False, "has_history": False,
        }
        with patch("apps.events.go_history._read", side_effect=lambda *a, **kw: response_data):
            response = self.client.patch(path, {"is_active": False}, format="json")
            self.assertEqual(response.status_code, 202, response.data)
            self.assertEqual(response.data["state"], "pending")
            self.assertEqual(self.client.delete(path).status_code, 409)
            managed.refresh_from_db()
            sealed, revisions = seal_managed_source_projection(self.project.pk, b"i" * 32)
            self.assertNotIn(managed.pk, dict(sealed))
            self.assertEqual(revisions[managed.pk], managed.updated_at)
            response_data.update(
                revision=managed.updated_at.isoformat(), published=False, paused=True,
                has_history=True,
            )
            self.assertEqual(self.client.get(path).data["state"], "paused")
            self.assertEqual(self.client.delete(path).status_code, 409)
            response_data["has_history"] = False
            self.assertEqual(self.client.delete(path).status_code, 204)

    def test_state_requires_boolean(self):
        self.assertEqual(
            self.client.patch(self.path(self.source), {"is_active": "false"},
                              format="json").status_code, 400,
        )
