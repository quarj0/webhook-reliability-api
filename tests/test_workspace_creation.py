from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.models import Account, Project


class WorkspaceCreationTests(TestCase):
    url = "/control/v1/workspaces/"

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="workspace-owner")
        self.original = Account.objects.create(name="Original", slug="original")
        AccountMembership.objects.create(account=self.original, user=self.user, role="owner")
        self.original_project = create_project(
            account_id=self.original.pk, name="Original", slug="original",
        )
        self.session, _ = ControlToken.issue(
            user=self.user, name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client = APIClient()

    def test_replacement_workspace_requires_deletion_and_is_repeat_safe(self):
        self.client.force_authenticate(self.user, token=self.session)
        key = str(uuid4())
        payload = {"name": "Sandbox", "request_id": key}
        blocked = self.client.post(self.url, payload, format="json")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.data["code"], "WORKSPACE_LIMIT")
        detail = f"/control/v1/workspaces/{self.original.pk}/"
        self.assertEqual(
            self.client.patch(detail, {"name": "Renamed"}, format="json").status_code,
            200,
        )
        self.assertEqual(
            self.client.delete(
                detail, {"confirmation_name": "Original"}, format="json",
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.delete(detail, {"confirmation_name": "Renamed"}, format="json").status_code,
            204,
        )
        self.original.refresh_from_db()
        self.assertFalse(self.original.is_active)
        self.assertTrue(self.user.is_active)
        self.assertEqual(self.client.get(detail).status_code, 404)
        response = self.client.post(self.url, payload, format="json")
        self.assertEqual(response.status_code, 201)
        workspace = Account.objects.get(pk=response.data["account_id"])
        project = Project.objects.get(pk=response.data["project_id"])
        self.assertNotEqual(workspace.pk, self.original.pk)
        self.assertEqual(project.account_id, workspace.pk)
        self.assertEqual(project.subscription.plan_code, "free")
        self.assertEqual(workspace.memberships.get().user_id, self.user.pk)
        self.assertFalse(project.api_keys.exists())
        self.assertEqual(self.original.projects.get().pk, self.original_project.pk)

        retry = self.client.post(self.url, payload, format="json")
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data, response.data)
        changed = self.client.post(self.url, {**payload, "name": "Different"}, format="json")
        self.assertEqual(changed.status_code, 400)
        blocked = self.client.post(
            self.url, {"name": "Third", "request_id": str(uuid4())}, format="json",
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.data["code"], "WORKSPACE_LIMIT")
        self.assertEqual(Account.objects.count(), 2)

        stranger = get_user_model().objects.create_user(username="workspace-stranger")
        self.client.force_authenticate(stranger)
        self.assertEqual(self.client.get(f"/control/v1/projects/{project.pk}/").status_code, 404)

    def test_retired_shared_workspace_does_not_block_owner_account_erasure(self):
        from apps.controlplane.account_erasure import ErasureBlocked, workspace_scope
        from apps.security.passwordless import registered_user

        other = get_user_model().objects.create_user(
            username="collaborator@example.test", email="collaborator@example.test",
        )
        AccountMembership.objects.create(account=self.original, user=other, role="viewer")
        with self.assertRaises(ErasureBlocked):
            workspace_scope(self.user)
        self.client.force_authenticate(self.user, token=self.session)
        detail = f"/control/v1/workspaces/{self.original.pk}/"
        self.assertEqual(
            self.client.delete(
                detail, {"confirmation_name": "Original"}, format="json",
            ).status_code,
            204,
        )
        self.assertEqual(workspace_scope(self.user), [])
        self.assertEqual(registered_user(other.email), other)
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertTrue(
            AccountMembership.objects.filter(account=self.original, user=other).exists()
        )

    def test_interactive_creation_returns_starter_key_only_once(self):
        self.original.is_active = False
        self.original.save(update_fields=["is_active"])
        self.client.force_authenticate(self.user, token=self.session)
        payload = {"name": "Replacement", "request_id": str(uuid4())}
        response = self.client.post(
            self.url, payload, format="json", HTTP_X_HOOKSTRIDE_INITIAL_KEY="1",
        )
        self.assertEqual(response.status_code, 201)
        project = Project.objects.get(pk=response.data["project_id"])
        key = project.api_keys.get()
        self.assertTrue(key.matches(response.data["initial_api_key"]))
        self.assertEqual(key.name, "Default API key")
        retry = self.client.post(
            self.url, payload, format="json", HTTP_X_HOOKSTRIDE_INITIAL_KEY="1",
        )
        self.assertEqual(retry.status_code, 200)
        self.assertNotIn("initial_api_key", retry.data)
        self.assertEqual(project.api_keys.count(), 1)

    def test_anonymous_management_and_revoked_sessions_cannot_create(self):
        data = {"name": "Sandbox", "request_id": str(uuid4())}
        self.assertEqual(self.client.post(self.url, data, format="json").status_code, 401)
        management, _ = ControlToken.issue(
            user=self.user, name="Management API access",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.force_authenticate(self.user, token=management)
        self.assertEqual(self.client.post(self.url, data, format="json").status_code, 403)
        self.session.revoke()
        self.client.force_authenticate(self.user, token=self.session)
        self.assertEqual(self.client.post(self.url, data, format="json").status_code, 403)
        self.assertEqual(Account.objects.count(), 1)

    def test_ownership_audit_ignores_memberships_and_retired_workspaces(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError

        other = Account.objects.create(name="Other", slug="other")
        membership = AccountMembership.objects.create(
            account=other, user=self.user, role=AccountMembership.Role.VIEWER,
        )
        output = StringIO()
        call_command("audit_workspace_ownership", stdout=output)
        self.assertIn("workspaces: 0", output.getvalue())

        membership.role = AccountMembership.Role.OWNER
        membership.save(update_fields=["role"])
        with self.assertRaises(CommandError):
            call_command("audit_workspace_ownership", stdout=StringIO())

        other.is_active = False
        other.save(update_fields=["is_active"])
        call_command("audit_workspace_ownership", stdout=StringIO())
        self.assertEqual(AccountMembership.objects.filter(user=self.user).count(), 2)

    def test_paid_workspace_also_blocks_second_workspace(self):
        original = self.original_project.subscription
        original.plan_code = "team"
        original.current_period_end = timezone.now() + timedelta(days=30)
        original.status = ProjectSubscription.Status.ACTIVE
        original.save()
        self.client.force_authenticate(self.user, token=self.session)
        for name in ("First Free", "Second Free"):
            result = self.client.post(
                self.url, {"name": name, "request_id": str(uuid4())}, format="json",
            )
            self.assertEqual(result.status_code, 403)
        self.assertEqual(self.client.post(
            self.url, {"name": "Third Free", "request_id": str(uuid4())}, format="json",
        ).status_code, 403)
        original.refresh_from_db()
        self.assertEqual(original.plan_code, "team")
