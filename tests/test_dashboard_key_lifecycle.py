"""Hookstride dashboard styling and project-scoped API-key lifecycle tests."""

import time
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.controlplane.mfa import _totp
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.controlplane.passwordless import verified_user
from apps.webhooks.models import APIKey
from tests.project_fixtures import create_test_project


class DashboardKeyLifecycleTests(TestCase):
    def setUp(self):
        self.user = verified_user(email="owner@example.com", workspace_name="Company")
        self.project = create_test_project(self.user)
        self.client.force_login(self.user)
        started = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(started.status_code, 200)
        code = _totp(started.json()["secret"], int(time.time()) // 30)
        enrolled = self.client.post(
            "/app/mfa/setup/confirm/", {"code": code}, secure=True
        )
        self.assertEqual(enrolled.status_code, 200)

    def test_expiry_selection_is_respected_and_key_name_is_not_prefilled(self):
        response = self.client.get("/app/", secure=True)
        self.assertContains(response, 'placeholder="Production API key"')
        self.assertNotContains(response, 'value="Production API key"')
        self.assertContains(response, 'name="expires_days"')
        # Rotation is an action on an existing key, not an empty-state action.
        self.assertNotContains(response, 'class="key-rotate-details"')
        self.assertContains(response, "HOOKSTRIDE")

        result = self.client.post(
            "/app/keys/create/",
            {
                "project_id": str(self.project.pk),
                "name": "Worker one",
                "expires_days": "7",
            },
            secure=True,
        )
        self.assertEqual(result.status_code, 200)
        key = APIKey.objects.get(project=self.project)
        self.assertTrue(key.is_usable())
        self.assertContains(result, "Rotate")
        self.assertContains(result, "Delete")
        self.assertLessEqual(key.expires_at, timezone.now() + timedelta(days=8))
        self.assertGreater(key.expires_at, timezone.now() + timedelta(days=6))
        self.assertTrue(
            WorkspaceAuditEvent.objects.filter(
                action="api_key.created", account=self.project.account
            ).exists()
        )

    def test_explicit_never_expire_is_allowed_but_not_implicit(self):
        result = self.client.post(
            "/app/keys/create/",
            {
                "project_id": str(self.project.pk),
                "name": "No expiration",
                "expires_days": "0",
            },
            secure=True,
        )
        self.assertEqual(result.status_code, 200)
        self.assertIsNone(APIKey.objects.get(name="No expiration").expires_at)

    def test_invalid_expiry_is_rejected_without_creating_key(self):
        for bad in ("malformed", "-10", "99999"):
            response = self.client.post(
                "/app/keys/create/",
                {
                    "project_id": str(self.project.pk),
                    "name": "Do not issue",
                    "expires_days": bad,
                },
                secure=True,
            )
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Choose a valid key lifetime.")
            self.assertEqual(APIKey.objects.count(), 0)

    def test_rotation_revokes_old_key_atomically_and_shows_new_once(self):
        key, original = APIKey.issue(project=self.project, name="Production")
        key.expires_at = timezone.now() + timedelta(days=20)
        key.save(update_fields=["expires_at"])
        response = self.client.post(
            "/app/keys/rotate/",
            {
                "project_id": str(self.project.pk),
                "key_id": str(key.pk),
                "expires_days": "30",
            },
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Replacement API key")
        key.refresh_from_db()
        self.assertFalse(key.is_usable())
        self.assertTrue(key.matches(original))
        replacement = APIKey.objects.exclude(pk=key.pk).get()
        self.assertTrue(replacement.is_usable())
        self.assertNotEqual(key.key_hash, replacement.key_hash)
        self.assertLessEqual(
            replacement.expires_at, timezone.now() + timedelta(days=31)
        )
        self.assertTrue(
            WorkspaceAuditEvent.objects.filter(action="api_key.rotated").exists()
        )
        # The replacement secret cannot be retrieved through a later GET.
        self.assertNotContains(
            self.client.get("/app/", secure=True), replacement.key_hash
        )

    def test_permanent_delete_removes_key_and_writes_audit_event(self):
        key, token = APIKey.issue(project=self.project, name="Retired")
        response = self.client.post(
            "/app/keys/delete/",
            {
                "project_id": str(self.project.pk),
                "key_id": str(key.pk),
            },
            secure=True,
        )
        self.assertRedirects(
            response,
            f"/app/?project={self.project.pk}#keys",
            fetch_redirect_response=False,
        )
        self.assertFalse(APIKey.objects.filter(pk=key.pk).exists())
        event = WorkspaceAuditEvent.objects.get(action="api_key.deleted")
        self.assertEqual(event.subject, str(key.pk))
        self.assertNotIn(token, str(event.metadata))

    def test_other_tenant_keys_are_not_rotatable_or_deletable(self):
        other_user = verified_user(email="someone@example.com", workspace_name="Other")
        other = create_test_project(other_user)
        key, _ = APIKey.issue(project=other, name="Other app")
        for endpoint in ("rotate", "delete"):
            response = self.client.post(
                f"/app/keys/{endpoint}/",
                {
                    "project_id": str(self.project.pk),
                    "key_id": str(key.pk),
                    "expires_days": "30",
                },
                secure=True,
            )
            self.assertEqual(response.status_code, 404)
            self.assertTrue(key.is_usable())

    def test_viewer_cannot_manage_api_keys(self):
        AccountMembership.objects.filter(user=self.user).update(
            role=AccountMembership.Role.VIEWER
        )
        key, _ = APIKey.issue(project=self.project, name="Restricted")
        for endpoint in ("rotate", "delete"):
            response = self.client.post(
                f"/app/keys/{endpoint}/",
                {
                    "project_id": str(self.project.pk),
                    "key_id": str(key.pk),
                    "expires_days": "30",
                },
                secure=True,
            )
            self.assertEqual(response.status_code, 403)
        key.refresh_from_db()
        self.assertTrue(key.is_active)

    def test_workspace_pages_render_with_consistent_navigation(self):
        team = self.client.get(
            f"/app/workspaces/{self.project.account_id}/team/", secure=True
        )
        self.assertEqual(team.status_code, 200)
        self.assertContains(team, "Team &amp; permissions")
        self.assertContains(team, "workspace-pages.css")
        self.assertContains(team, 'aria-label="Hookstride dashboard"')
        billing = self.client.get(
            f"/app/projects/{self.project.pk}/billing/", secure=True
        )
        self.assertEqual(billing.status_code, 200)
        self.assertContains(billing, "Billing for Production")
        control = self.client.get("/app/tokens/new/", secure=True)
        self.assertEqual(control.status_code, 200)
        self.assertContains(control, "Generate a management token")
        docs = self.client.get("/docs/")
        self.assertContains(docs, 'aria-label="Hookstride documentation"')
