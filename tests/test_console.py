"""End-to-end dashboard onboarding and isolation tests."""

import re
import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from apps.controlplane.mfa import _totp
from apps.controlplane.models import (
    AccountMembership,
    EmailChallenge,
    ProjectSubscription,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly
from tests.project_fixtures import create_test_project, grant_test_team

User = get_user_model()


class ConsoleOnboardingTests(TestCase):
    def setUp(self):
        cache.clear()

    def _request_code(self, *, email, url, workspace_name=None):
        payload = {"email": email}
        if workspace_name is not None:
            payload["workspace_name"] = workspace_name
        with patch("apps.controlplane.passwordless._mail") as mail:
            response = self.client.post(reverse(url), payload, secure=True)
        self.assertEqual(response.status_code, 302)
        challenge = EmailChallenge.objects.filter(email=email).latest("created_at")
        code = re.search(r"code is ([0-9]{8})\b", mail.call_args.args[2]).group(1)
        return challenge, code

    def _verify_code(self, challenge, code):
        return self.client.post(
            reverse("console-verify"),
            {"challenge": str(challenge.pk), "code": code},
            secure=True,
        )

    def register(self, email="owner@example.com", *, with_project=True):
        challenge, code = self._request_code(
            email=email,
            url="console-register",
            workspace_name="Acme Webhooks",
        )
        self.assertFalse(User.objects.filter(username=email).exists())
        response = self._verify_code(challenge, code)
        self.assertTrue(User.objects.filter(username=email).exists())
        start = self.client.post("/app/mfa/setup/start/", secure=True)
        self.assertEqual(start.status_code, 200)
        code = _totp(start.json()["secret"], int(time.time()) // 30)
        result = self.client.post(
            "/app/mfa/setup/confirm/", {"code": code}, secure=True
        )
        self.assertEqual(result.status_code, 200)
        self.recovery_codes = result.json()["recovery_codes"]
        if with_project:
            create_test_project(User.objects.get(username=email))
        return response

    def test_registration_creates_workspace_without_a_project(self):
        response = self.register(with_project=False)
        self.assertRedirects(response, reverse("console"))
        self.assertEqual(Account.objects.count(), 1)
        self.assertFalse(Project.objects.exists())
        self.assertFalse(ProjectSubscription.objects.exists())
        self.assertEqual(
            AccountMembership.objects.get().role, AccountMembership.Role.OWNER
        )
        self.assertContains(self.client.get(reverse("console")), "No projects yet")
        created = self.client.post(
            reverse("console-create-project"),
            {"account_id": str(Account.objects.get().pk), "name": "Production"},
        )
        self.assertRedirects(created, f"/app/?project={Project.objects.get().pk}")
        self.assertEqual(ProjectSubscription.objects.count(), 1)
        response = self.client.get(reverse("console"))
        self.assertContains(response, "Three steps to your first webhook")
        self.assertContains(response, "Add destination")
        self.assertContains(response, "booking.confirmed")
        self.assertContains(response, "message notifications")
        self.assertContains(response, "#event-use-cases")

    def test_delete_last_project_returns_to_create_project(self):
        self.register()
        project = Project.objects.get()
        self.assertContains(self.client.get(reverse("console")), "Delete project")
        url = reverse("console-delete-project", args=[project.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        denied = self.client.post(url, {"confirmation_name": "incorrect"}, follow=True)
        self.assertContains(denied, "Enter the exact project name")
        self.assertTrue(Project.objects.get(pk=project.pk).is_active)
        response = self.client.post(url, {"confirmation_name": project.name}, follow=True)
        self.assertContains(response, "Project deleted.")
        self.assertContains(response, "No projects yet")
        self.assertNotIn("console_selected_project_id", self.client.session)
        self.assertEqual(
            self.client.get(reverse("console"), {"project": str(project.pk)}).status_code,
            404,
        )

    def test_console_requires_sign_in(self):
        response = self.client.get(reverse("console"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("console-login"), response["Location"])

    def test_invalid_signup_does_not_create_account(self):
        response = self.client.post(
            reverse("console-register"),
            {"email": "bad@example.com", "workspace_name": ""},
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "required")
        self.assertEqual(User.objects.count(), 0)

    def test_sign_in_and_sign_out(self):
        self.register()
        self.client.post(reverse("console-logout"))
        # Simulate the one-minute resend cooldown having elapsed.
        cache.clear()
        challenge, code = self._request_code(
            email="owner@example.com", url="console-login"
        )
        response = self._verify_code(challenge, code)
        self.assertRedirects(response, reverse("console-mfa-challenge"))
        response = self.client.post(
            reverse("console-mfa-challenge"),
            {"code": self.recovery_codes[0]},
            secure=True,
        )
        self.assertRedirects(response, reverse("console"))
        response = self.client.post(reverse("console-logout"))
        self.assertRedirects(response, reverse("docs"))
        self.assertEqual(self.client.get(reverse("console")).status_code, 302)

    def test_team_owner_can_create_second_project_without_manual_api_calls(self):
        self.register()
        project = Project.objects.get()
        grant_test_team(project.account, project)
        response = self.client.post(
            reverse("console-create-project"),
            {"project_id": str(project.id), "name": "Staging"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Project.objects.count(), 2)
        created = Project.objects.get(slug="staging")
        self.assertEqual(created.account_id, project.account_id)
        self.assertEqual(created.subscription.plan_code, "free")
        self.assertIn(str(created.id), response["Location"])

    def test_selected_project_persists_across_refresh_and_dashboard_links(self):
        self.register()
        original = Project.objects.get()
        grant_test_team(original.account, original)
        response = self.client.post(
            reverse("console-create-project"),
            {"project_id": str(original.id), "name": "Development"},
        )
        self.assertEqual(response.status_code, 302)
        selected = Project.objects.get(slug="development")

        # The selector uses ?project=..., but subsequent sidebar navigation
        # returns to /app/ without that query parameter.
        switched = self.client.get(reverse("console"), {"project": str(selected.id)})
        self.assertContains(switched, "Development project")
        self.assertContains(switched, 'name="project"')
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(selected.id)
        )
        refreshed = self.client.get(reverse("console"))
        self.assertContains(refreshed, "Development project")
        self.assertContains(refreshed, "Development")
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(selected.id)
        )

        # Returning to the original project also persists.
        self.client.get(reverse("console"), {"project": str(original.id)})
        self.assertContains(self.client.get(reverse("console")), "Production project")

    def test_stale_session_project_falls_back_to_accessible_project(self):
        self.register()
        original = Project.objects.get()
        created = Project.objects.create(
            account=original.account, name="Staging", slug="staging"
        )
        self.client.get(reverse("console"), {"project": str(created.id)})
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(created.id)
        )
        created.is_active = False
        created.save(update_fields=["is_active"])

        fallback = self.client.get(reverse("console"))
        self.assertEqual(fallback.status_code, 200)
        self.assertContains(fallback, "Production project")
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(original.id)
        )

    def test_explicit_unauthorized_or_invalid_project_does_not_replace_selection(self):
        from apps.controlplane.passwordless import verified_user

        self.register()
        selected = Project.objects.get()
        # Registration redirects to the console; visit it once to establish
        # the initial session selection before testing rejected overrides.
        self.assertEqual(self.client.get(reverse("console")).status_code, 200)
        second = verified_user(
            email="outsider@example.com", workspace_name="Other workspace"
        )
        outsider_project = create_test_project(second)

        self.assertEqual(
            self.client.get(
                reverse("console"), {"project": str(outsider_project.id)}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("console"), {"project": "invalid-id"}).status_code,
            404,
        )
        self.assertEqual(
            self.client.session["console_selected_project_id"], str(selected.id)
        )
        self.assertContains(self.client.get(reverse("console")), "Production project")

    def test_create_key_shows_secret_once_and_stores_hash(self):
        self.register()
        project = Project.objects.get()
        response = self.client.post(
            reverse("console-create-key"),
            {"project_id": str(project.id), "name": "Production backend"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your API key")
        key = APIKey.objects.get()
        self.assertIsNotNone(key.expires_at)
        self.assertNotIn(key.key_hash, response.content.decode())
        self.assertContains(response, key.prefix)
        follow_up = self.client.get(reverse("console"))
        self.assertNotContains(follow_up, "Your API key")
        self.assertContains(follow_up, key.masked_key)

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_create_endpoint_and_deliver_test_event(self, validate_url):
        self.register()
        project = Project.objects.get()
        response = self.client.post(
            reverse("console-create-endpoint"),
            {
                "project_id": str(project.id),
                "name": "Production receiver",
                "url": "https://receiver.example/webhooks",
            },
        )
        self.assertEqual(response.status_code, 200)
        endpoint = Endpoint.objects.get()
        self.assertEqual(endpoint.project_id, project.id)
        self.assertContains(response, endpoint.signing_secret)
        validate_url.assert_called_once()
        self.assertNotContains(
            self.client.get(reverse("console")), endpoint.signing_secret
        )

        with (
            patch("apps.controlplane.dashboard.deliver_event.delay") as deliver,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                reverse("console-send-test"),
                {"project_id": str(project.id), "endpoint_id": str(endpoint.id)},
            )
        self.assertEqual(response.status_code, 302)
        event = Event.objects.get()
        self.assertEqual(event.event_type, "webhook.test")
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        deliver.assert_called_once_with(str(event.id))
        self.assertContains(self.client.get(reverse("console")), "webhook.test")

    def test_invalid_project_ids_return_not_found(self):
        self.register()
        self.assertEqual(
            self.client.get(reverse("console"), {"project": "not-a-uuid"}).status_code,
            404,
        )

    def test_unrelated_user_cannot_read_or_mutate_project(self):
        self.register()
        project = Project.objects.get()
        self.client.post(reverse("console-logout"))
        other = User.objects.create_user(
            username="other@example.com",
            email="other@example.com",
            password=None,
        )
        self.client.force_login(other)
        self.assertEqual(
            self.client.get(
                reverse("console"), {"project": str(project.id)}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("console-create-key"),
                {"project_id": str(project.id), "name": "Stolen"},
            ).status_code,
            404,
        )
        self.assertEqual(APIKey.objects.count(), 0)

    def test_viewer_cannot_issue_keys_or_create_endpoints(self):
        self.register()
        owner_membership = AccountMembership.objects.get()
        viewer = User.objects.create_user(
            username="viewer@example.com",
            email="viewer@example.com",
            password=None,
        )
        AccountMembership.objects.create(
            user=viewer,
            account=owner_membership.account,
            role=AccountMembership.Role.VIEWER,
        )
        self.client.force_login(viewer)
        project = Project.objects.get()
        self.assertEqual(
            self.client.post(
                reverse("console-create-key"),
                {"project_id": str(project.id), "name": "Viewer key"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("console-create-endpoint"),
                {
                    "project_id": str(project.id),
                    "name": "Viewer endpoint",
                    "url": "https://receiver.example/webhooks",
                },
            ).status_code,
            403,
        )
        self.assertEqual(APIKey.objects.count(), 0)
        self.assertEqual(Endpoint.objects.count(), 0)
        self.assertEqual(
            self.client.post(
                reverse("console-create-project"),
                {"project_id": str(project.id), "name": "Unauthorized"},
            ).status_code,
            403,
        )

    def test_cross_project_endpoint_cannot_be_used_for_test_delivery(self):
        self.register()
        project = Project.objects.get()
        endpoint = Endpoint.objects.create(
            project=project,
            name="Protected",
            url="https://receiver.example/webhook",
        )
        self.client.post(reverse("console-logout"))
        other = User.objects.create_user(
            username="other@example.com",
            email="other@example.com",
            password=None,
        )
        self.client.force_login(other)
        self.assertEqual(
            self.client.post(
                reverse("console-send-test"),
                {"project_id": str(project.id), "endpoint_id": str(endpoint.id)},
            ).status_code,
            404,
        )
        self.assertEqual(Event.objects.count(), 0)

    def test_csrf_protects_credentials(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            reverse("console-login"),
            {"email": "owner@example.com"},
        )
        self.assertEqual(response.status_code, 403)
