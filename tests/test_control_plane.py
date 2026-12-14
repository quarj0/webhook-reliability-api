"""Control API authorization, provisioning, and tenant isolation under passwordless auth."""

import re
import time
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.controlplane.mfa import _totp
from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    ProjectSubscription,
    WorkspaceAuditEvent,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project
from tests.project_fixtures import create_test_project, grant_test_team

User = get_user_model()


class ControlPlaneTests(APITestCase):
    def setUp(self):
        cache.clear()

    def request_code(self, *, email="owner@example.com", workspace=""):
        payload = {"email": email}
        if workspace:
            payload["workspace_name"] = workspace
        with patch("apps.controlplane.passwordless._mail") as mail:
            response = self.client.post(
                "/control/v1/auth/email/start/",
                payload,
                format="json",
                secure=True,
            )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["expires_in"], 600)
        code_match = re.search(r"code is ([0-9]{8})\b", mail.call_args.args[2])
        self.assertIsNotNone(code_match)
        return response.data["challenge"], code_match.group(1)

    def verify_code(self, challenge, code):
        return self.client.post(
            "/control/v1/auth/email/verify/",
            {"challenge": challenge, "code": code},
            format="json",
            secure=True,
        )

    def register(self, *, email="owner@example.com"):
        """Proof of email creates owner/workspace but cannot bypass mandatory MFA."""
        challenge, code = self.request_code(email=email, workspace="Acme Webhooks")
        self.assertFalse(User.objects.filter(username=email).exists())
        result = self.verify_code(challenge, code)
        self.assertEqual(result.status_code, 403)
        user = User.objects.get(username=email)
        self.assertFalse(user.has_usable_password())
        return user

    def provision_mfa_token(self, user):
        self.client.force_login(user)
        start = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(start.status_code, 200)
        self.assertIn("otpauth://", start.json()["uri"])
        code = _totp(start.json()["secret"], int(time.time()) // 30)
        result = self.client.post(
            "/app/mfa/setup/confirm/", {"code": code}, secure=True
        )
        self.assertEqual(result.status_code, 200)
        self.recovery_codes = result.json()["recovery_codes"]
        self.assertEqual(len(self.recovery_codes), 10)
        response = self.client.post("/app/tokens/new/", secure=True)
        self.assertEqual(response.status_code, 200)
        token = response.json()["token"]
        self.client.logout()
        return token

    def authorize_owner(self, *, with_project=True):
        user = self.register()
        if with_project:
            create_test_project(user)
        token = self.provision_mfa_token(user)
        return user, {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_registration_creates_workspace_and_control_token_without_projects(self):
        user, auth = self.authorize_owner(with_project=False)
        membership = AccountMembership.objects.get(user=user)
        token = ControlToken.objects.get(user=user)
        raw = auth["HTTP_AUTHORIZATION"].split("Bearer ", 1)[1]

        self.assertEqual(membership.role, AccountMembership.Role.OWNER)
        self.assertFalse(Project.objects.exists())
        self.assertFalse(ProjectSubscription.objects.exists())
        self.assertEqual(self.client.get("/control/v1/projects/", **auth).data, [])
        self.assertTrue(raw.startswith("whrctl_"))
        self.assertIsNotNone(token.mfa_verified_at)
        self.assertNotEqual(token.token_hash, raw)
        self.assertTrue(token.matches(raw))

    def test_control_token_can_read_profile_and_projects(self):
        _, auth = self.authorize_owner()
        me = self.client.get("/control/v1/me/", **auth)
        projects = self.client.get("/control/v1/projects/", **auth)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data["user"]["email"], "owner@example.com")
        self.assertEqual(me.data["memberships"][0]["role"], "owner")
        self.assertEqual(projects.status_code, 200)
        self.assertEqual(projects.data[0]["role"], "owner")
        self.assertEqual(projects.data[0]["subscription"]["plan_code"], "free")

    def test_owner_can_create_the_first_project_explicitly(self):
        user, auth = self.authorize_owner(with_project=False)
        account = AccountMembership.objects.get(user=user).account
        response = self.client.post(
            "/control/v1/projects/",
            {"account_id": str(account.pk), "name": "My first project"},
            format="json",
            **auth,
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["subscription"]["plan_code"], "free")
        self.assertEqual(response.data["monthly_event_quota"], 50000)
        self.assertEqual(Project.objects.get().slug, "my-first-project")

    def test_inspector_search_matches_correlation_and_destination_without_crossing_tenants(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://receiver.example.test/",
        )
        event = Event.objects.create(
            endpoint=endpoint, event_type="payment.test", payload={}, idempotency_key="run-123",
        )
        foreign = Project.objects.create(
            account=Account.objects.create(name="Foreign", slug="foreign-inspector"),
            name="Foreign", slug="foreign",
        )
        other_endpoint = Endpoint.objects.create(
            project=foreign, name="Other", url="https://other.example.test/",
        )
        Event.objects.create(
            endpoint=other_endpoint, event_type="payment.test", payload={},
            idempotency_key="run-123",
        )
        root = f"/control/v1/projects/{project.pk}/events/"
        for params in (
            {"q": str(event.pk)}, {"q": str(endpoint.pk)},
            {"q": "run-123"}, {"idempotency_key": "run-123"},
        ):
            result = self.client.get(root, params, **auth)
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual([str(row["id"]) for row in result.data["results"]], [str(event.pk)])
        self.assertEqual(
            self.client.get(root, {"idempotency_key": "RUN-123"}, **auth).data["count"], 0,
        )
        self.assertEqual(
            self.client.get(root, {"idempotency_key": "x" * 256}, **auth).status_code, 400,
        )
        self.assertEqual(
            self.client.get(root + "export/", {"q": "run-123"}, **auth).status_code, 200,
        )

    def test_project_deletion_disables_access_and_preserves_records(self):
        user, auth = self.authorize_owner()
        project = Project.objects.get()
        key, raw_key = APIKey.issue(project=project, name="Integration")
        endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://receiver.example.test/"
        )
        event = Event.objects.create(endpoint=endpoint, event_type="test", payload={})
        url = f"/control/v1/projects/{project.pk}/"

        self.assertIn("DELETE", self.client.get(url, **auth)["Allow"])
        self.assertEqual(
            self.client.delete(
                url, {"confirmation_name": "wrong"}, format="json", **auth,
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.delete(
                url, {"confirmation_name": project.name}, format="json", **auth,
            ).status_code,
            204,
        )
        self.assertEqual(self.client.get(url, **auth).status_code, 404)
        self.assertEqual(self.client.delete(url, **auth).status_code, 404)
        self.assertEqual(self.client.get("/control/v1/projects/", **auth).data, [])
        self.assertEqual(
            self.client.get("/api/v1/project/", HTTP_AUTHORIZATION=f"Bearer {raw_key}").status_code,
            401,
        )
        project.refresh_from_db()
        self.assertFalse(project.is_active)
        self.assertTrue(APIKey.objects.filter(pk=key.pk).exists())
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())
        self.assertTrue(ProjectSubscription.objects.filter(project=project).exists())
        audit = WorkspaceAuditEvent.objects.get(action="project.deleted")
        self.assertEqual((audit.account_id, audit.actor, audit.subject),
                         (project.account_id, user, str(project.pk)))

    def test_project_deletion_requires_ownership_and_is_tenant_scoped(self):
        user, auth = self.authorize_owner()
        membership = AccountMembership.objects.get(user=user)
        project = Project.objects.get()
        other_account = Account.objects.create(name="Other company", slug="other-company")
        outsider = Project.objects.create(account=other_account, name="Other", slug="other")
        self.assertEqual(
            self.client.delete(f"/control/v1/projects/{outsider.pk}/", **auth).status_code, 404
        )

        membership.role = AccountMembership.Role.ADMIN
        membership.save(update_fields=["role"])
        self.assertEqual(
            self.client.delete(f"/control/v1/projects/{project.pk}/", **auth).status_code, 403
        )
        self.assertEqual(Project.objects.filter(is_active=True).count(), 2)
        self.assertFalse(WorkspaceAuditEvent.objects.filter(action="project.deleted").exists())

    def test_login_and_logout_rotate_dashboard_access(self):
        user, auth = self.authorize_owner()
        first_token = auth["HTTP_AUTHORIZATION"].split("Bearer ", 1)[1]
        cache.clear()  # A new sign-in after the one-minute resend interval.
        challenge, code = self.request_code(email=user.email)
        # Email proof alone does not issue another owner token.
        self.assertEqual(self.verify_code(challenge, code).status_code, 403)
        self.client.force_login(user)
        pending = self.client.get("/app/tokens/new/", secure=True)
        self.assertEqual(pending.status_code, 302)
        self.assertIn("/app/mfa/", pending["Location"])
        verified = self.client.post(
            "/app/mfa/", {"code": self.recovery_codes[0]}, secure=True
        )
        self.assertEqual(verified.status_code, 302)
        second = self.client.post("/app/tokens/new/", secure=True)
        self.assertEqual(second.status_code, 200)
        second_token = second.json()["token"]
        self.client.logout()
        self.assertNotEqual(first_token, second_token)
        logout = self.client.post(
            "/control/v1/auth/logout/",
            HTTP_AUTHORIZATION=f"Bearer {second_token}",
        )
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(
            self.client.get(
                "/control/v1/me/",
                HTTP_AUTHORIZATION=f"Bearer {second_token}",
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                "/control/v1/me/",
                HTTP_AUTHORIZATION=f"Bearer {first_token}",
            ).status_code,
            200,
        )

    def test_owner_can_issue_and_revoke_project_api_key(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        issued = self.client.post(
            f"/control/v1/projects/{project.id}/api-keys/",
            {"name": "Production application", "expires_days": 30},
            format="json",
            **auth,
        )
        self.assertEqual(issued.status_code, 201)
        self.assertTrue(issued.data["key"].startswith("whrk_"))
        api_key = APIKey.objects.get(id=issued.data["api_key"]["id"])
        self.assertTrue(api_key.matches(issued.data["key"]))
        self.assertIsNotNone(api_key.expires_at)

        revoked = self.client.delete(
            f"/control/v1/projects/{project.id}/api-keys/{api_key.id}/",
            **auth,
        )
        self.assertEqual(revoked.status_code, 204)
        api_key.refresh_from_db()
        self.assertFalse(api_key.is_active)
        self.assertIsNotNone(api_key.revoked_at)

    def test_viewer_cannot_issue_api_keys(self):
        owner, _ = self.authorize_owner()
        membership = AccountMembership.objects.get(user=owner)
        project = Project.objects.get(account=membership.account)
        viewer = User(username="viewer@example.com", email="viewer@example.com")
        viewer.set_unusable_password()
        viewer.save()
        AccountMembership.objects.create(
            account=membership.account,
            user=viewer,
            role=AccountMembership.Role.VIEWER,
        )
        _, raw_token = ControlToken.issue(
            user=viewer,
            name="Viewer session",
            expires_at=timezone.now() + timedelta(hours=2),
        )
        response = self.client.post(
            f"/control/v1/projects/{project.id}/api-keys/",
            {"name": "Should fail"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {raw_token}",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(APIKey.objects.count(), 0)

    def test_repeated_email_verification_reuses_original_workspace(self):
        user = self.register()
        cache.clear()
        challenge, code = self.request_code(
            email=user.email, workspace="Should not create a duplicate"
        )
        self.assertEqual(self.verify_code(challenge, code).status_code, 403)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(AccountMembership.objects.filter(user=user).count(), 1)
        self.assertFalse(Project.objects.exists())

    def test_passwordless_registration_does_not_create_password(self):
        user = self.register()
        self.assertFalse(user.has_usable_password())

    def test_registration_email_is_bounded_by_username_column(self):
        response = self.client.post(
            "/control/v1/auth/email/start/",
            {"email": f"{'a' * 140}@example.com"},
            format="json",
            secure=True,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.data)
        self.assertEqual(User.objects.count(), 0)

    def test_invalid_verification_does_not_provision_user(self):
        challenge, _ = self.request_code(workspace="Acme Webhooks")
        response = self.verify_code(challenge, "AAAAAAAA")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(User.objects.count(), 0)
        self.assertFalse(Project.objects.exists())

    def test_owner_can_update_project_name_and_slug_without_changing_tenancy(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        old_account = project.account_id
        old_quota = project.monthly_event_quota
        response = self.client.patch(
            f"/control/v1/projects/{project.id}/",
            {"name": "New Production", "slug": "new-production"},
            format="json", **auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        project.refresh_from_db()
        self.assertEqual(project.name, "New Production")
        self.assertEqual(project.slug, "new-production")
        self.assertEqual(project.account_id, old_account)
        self.assertEqual(project.monthly_event_quota, old_quota)
        self.assertEqual(response.data["role"], "owner")
        self.assertNotIn("signing_secret", response.data)

    def test_rename_generates_slug_without_explicit_slug(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        response = self.client.patch(
            f"/control/v1/projects/{project.id}/",
            {"name": "New project name"}, format="json", **auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        project.refresh_from_db()
        self.assertEqual(project.name, "New project name")
        self.assertEqual(project.slug, "new-project-name")

    def test_edit_key_metadata_preserves_digest_and_cannot_revive_revoked_key(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        key, raw = APIKey.issue(project=project, name="Original")
        url = f"/control/v1/projects/{project.id}/api-keys/{key.id}/"
        response = self.client.patch(
            url, {"name": "Renamed", "expires_days": 30}, format="json", **auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn("key", response.data)
        key.refresh_from_db()
        self.assertEqual(key.name, "Renamed")
        self.assertTrue(key.matches(raw))
        self.assertGreater(key.expires_at, timezone.now() + timedelta(days=29))
        invalid = self.client.patch(url, {"is_active": True}, format="json", **auth)
        self.assertEqual(invalid.status_code, 400)
        key.revoke()
        denied = self.client.patch(url, {"expires_days": 90}, format="json", **auth)
        self.assertEqual(denied.status_code, 409)
        key.refresh_from_db()
        self.assertFalse(key.is_active)

    def test_project_update_rejects_conflicting_slug_and_restricted_fields(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        Project.objects.create(
            account=project.account, name="Staging", slug="staging"
        )
        url = f"/control/v1/projects/{project.id}/"
        for payload in (
            {"slug": "staging"},
            {"is_active": False},
            {"monthly_event_quota": 999999999},
            {"account_id": str(project.account_id)},
            {},
            {"name": " "},
        ):
            response = self.client.patch(url, payload, format="json", **auth)
            self.assertEqual(response.status_code, 400, response.data)
        project.refresh_from_db()
        self.assertEqual(project.name, "Production")
        self.assertTrue(project.is_active)

    def test_project_update_requires_admin_role_and_cannot_cross_workspaces(self):
        owner, auth = self.authorize_owner()
        project = Project.objects.get()
        viewer = User.objects.create_user(
            username="readonly@example.com", email="readonly@example.com"
        )
        AccountMembership.objects.create(
            account=project.account, user=viewer,
            role=AccountMembership.Role.VIEWER,
        )
        _, raw = ControlToken.issue(
            user=viewer, name="Viewer test",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        url = f"/control/v1/projects/{project.id}/"
        denied = self.client.patch(
            url, {"name": "Not allowed"}, format="json",
            HTTP_AUTHORIZATION=f"Bearer {raw}",
        )
        self.assertEqual(denied.status_code, 403)
        other_account = Account.objects.create(name="Other", slug="other-workspace")
        outsider = Project.objects.create(
            account=other_account, name="Outside", slug="outside"
        )
        outside = self.client.patch(
            f"/control/v1/projects/{outsider.id}/",
            {"name": "Cross tenant"}, format="json", **auth,
        )
        self.assertEqual(outside.status_code, 404)
        project.refresh_from_db()
        outsider.refresh_from_db()
        self.assertEqual(project.name, "Production")
        self.assertEqual(outsider.name, "Outside")

    def test_project_slug_integrity_race_returns_validation_error(self):
        _, auth = self.authorize_owner()
        project = Project.objects.get()
        grant_test_team(project.account, project)
        with patch.object(Project.objects, "create", side_effect=IntegrityError):
            response = self.client.post(
                "/control/v1/projects/",
                {
                    "account_id": str(project.account_id),
                    "name": "Secondary",
                    "slug": "secondary",
                },
                format="json",
                **auth,
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("slug", response.data)

    def test_inactive_projects_and_accounts_cannot_be_accessed_directly(self):
        _, auth = self.authorize_owner()
        project = Project.objects.select_related("account").get()
        detail_url = f"/control/v1/projects/{project.id}/"
        project.is_active = False
        project.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(detail_url, **auth).status_code, 404)
        project.is_active = True
        project.save(update_fields=["is_active"])
        project.account.is_active = False
        project.account.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(detail_url, **auth).status_code, 404)
