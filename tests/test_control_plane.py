from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from rest_framework.test import APITestCase

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.webhooks.models import APIKey, Project

User = get_user_model()


class ControlPlaneTests(APITestCase):
    password = "S3cure!LongPassphrase-2048"

    def register(self, email="owner@example.com", password=None):
        return self.client.post(
            "/control/v1/auth/register/",
            {
                "email": email,
                "password": password or self.password,
                "account_name": "Acme Webhooks",
                "project_name": "Production",
            },
            format="json",
        )

    def test_registration_bootstraps_customer_account_and_control_token(self):
        response = self.register()

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["token"].startswith("whrctl_"))
        user = User.objects.get(username="owner@example.com")
        membership = AccountMembership.objects.get(user=user)
        project = Project.objects.get(account=membership.account)
        subscription = ProjectSubscription.objects.get(project=project)
        token = ControlToken.objects.get(user=user)

        self.assertEqual(membership.role, AccountMembership.Role.OWNER)
        self.assertEqual(project.monthly_event_quota, 1000)
        self.assertEqual(subscription.provider, ProjectSubscription.Provider.DIRECT)
        self.assertEqual(subscription.plan_code, "free")
        self.assertNotEqual(token.token_hash, response.data["token"])
        self.assertTrue(token.matches(response.data["token"]))

    def test_control_token_can_read_profile_and_projects(self):
        registration = self.register()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {registration.data['token']}"}

        me = self.client.get("/control/v1/me/", **auth)
        projects = self.client.get("/control/v1/projects/", **auth)

        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data["user"]["email"], "owner@example.com")
        self.assertEqual(me.data["memberships"][0]["role"], "owner")
        self.assertEqual(projects.status_code, 200)
        self.assertEqual(projects.data[0]["role"], "owner")
        self.assertEqual(projects.data[0]["subscription"]["plan_code"], "free")

    def test_login_and_logout_rotate_dashboard_access(self):
        registration = self.register()
        first_token = registration.data["token"]

        login = self.client.post(
            "/control/v1/auth/login/",
            {"email": "owner@example.com", "password": self.password},
            format="json",
        )
        self.assertEqual(login.status_code, 200)
        second_token = login.data["token"]
        self.assertNotEqual(first_token, second_token)

        logout = self.client.post(
            "/control/v1/auth/logout/",
            HTTP_AUTHORIZATION=f"Bearer {second_token}",
        )
        self.assertEqual(logout.status_code, 204)

        rejected = self.client.get(
            "/control/v1/me/",
            HTTP_AUTHORIZATION=f"Bearer {second_token}",
        )
        self.assertEqual(rejected.status_code, 401)

        still_valid = self.client.get(
            "/control/v1/me/",
            HTTP_AUTHORIZATION=f"Bearer {first_token}",
        )
        self.assertEqual(still_valid.status_code, 200)

    def test_owner_can_issue_and_revoke_project_api_key(self):
        registration = self.register()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {registration.data['token']}"}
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
        self.register()
        owner = User.objects.get(username="owner@example.com")
        membership = AccountMembership.objects.get(user=owner)
        project = Project.objects.get(account=membership.account)

        viewer = User.objects.create_user(
            username="viewer@example.com",
            email="viewer@example.com",
            password=self.password,
        )
        AccountMembership.objects.create(
            account=membership.account,
            user=viewer,
            role=AccountMembership.Role.VIEWER,
        )
        viewer_token, raw_token = ControlToken.issue(
            user=viewer,
            name="Viewer session",
            expires_at=ControlToken.objects.get(user=owner).expires_at,
        )
        self.assertIsNotNone(viewer_token)

        response = self.client.post(
            f"/control/v1/projects/{project.id}/api-keys/",
            {"name": "Should fail"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {raw_token}",
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(APIKey.objects.count(), 0)

    def test_duplicate_registration_is_rejected(self):
        first = self.register()
        second = self.register()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 400)
        self.assertIn("email", second.data)

    def test_registration_password_is_validated_against_pending_user(self):
        email = "similar-password-owner@example.com"
        response = self.register(email=email, password=email)

        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.data)
        self.assertEqual(User.objects.count(), 0)

    def test_registration_email_is_bounded_by_username_column(self):
        email = f"{'a' * 140}@example.com"
        response = self.register(email=email)

        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.data)
        self.assertEqual(User.objects.count(), 0)

    def test_registration_integrity_race_returns_validation_error(self):
        with patch.object(User.objects, "create_user", side_effect=IntegrityError):
            response = self.register()

        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.data)

    def test_project_slug_integrity_race_returns_validation_error(self):
        registration = self.register()
        project = Project.objects.get()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {registration.data['token']}"}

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
        registration = self.register()
        project = Project.objects.select_related("account").get()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {registration.data['token']}"}
        detail_url = f"/control/v1/projects/{project.id}/"

        project.is_active = False
        project.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(detail_url, **auth).status_code, 404)

        project.is_active = True
        project.save(update_fields=["is_active"])
        project.account.is_active = False
        project.account.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(detail_url, **auth).status_code, 404)
