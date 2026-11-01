"""End-to-end dashboard onboarding and isolation tests."""

import re
import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from apps.controlplane.mfa import _totp
from apps.controlplane.models import AccountMembership, EmailChallenge, ProjectSubscription
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project, UsageMonthly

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
        code = re.search(
            r"code is ([A-Z2-9]{8})", mail.call_args.args[2]
        ).group(1)
        return challenge, code

    def _verify_code(self, challenge, code):
        return self.client.post(
            reverse("console-verify"),
            {"challenge": str(challenge.pk), "code": code},
            secure=True,
        )

    def register(self, email="owner@example.com"):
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
        result = self.client.post("/app/mfa/setup/confirm/", {"code": code}, secure=True)
        self.assertEqual(result.status_code, 200)
        self.recovery_codes = result.json()["recovery_codes"]
        return response

    def test_registration_creates_workspace_and_session(self):
        response = self.register()
        self.assertRedirects(response, reverse("console"))
        self.assertEqual(Account.objects.count(), 1)
        self.assertEqual(Project.objects.count(), 1)
        self.assertEqual(ProjectSubscription.objects.count(), 1)
        self.assertEqual(
            AccountMembership.objects.get().role, AccountMembership.Role.OWNER
        )
        response = self.client.get(reverse("console"))
        self.assertContains(response, "Three steps to your first webhook")
        self.assertContains(response, "Add destination")
        self.assertContains(response, "booking.confirmed")
        self.assertContains(response, "message notifications")
        self.assertContains(response, "#event-use-cases")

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

    def test_owner_can_create_second_project_without_manual_api_calls(self):
        self.register()
        project = Project.objects.get()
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

    def test_selected_project_survives_refresh_and_navigation(self):
        self.register()
        default = Project.objects.get()
        created = self.client.post(
            reverse("console-create-project"),
            {"project_id": str(default.pk), "name": "Staging"},
        )
        self.assertEqual(created.status_code, 302)
        second = Project.objects.get(slug="staging")
        self.assertContains(
            self.client.get(reverse("console"), {"project": str(second.pk)}),
            "Staging project",
        )
        refreshed = self.client.get(reverse("console"))
        self.assertContains(refreshed, "Staging project")
        self.assertContains(
            refreshed,
            f'<option value="{second.pk}" selected>',
        )
        billing = self.client.get(
            reverse("console-billing", args=[second.pk]), secure=True
        )
        self.assertEqual(billing.status_code, 200)
        refreshed_again = self.client.get(reverse("console"))
        self.assertContains(refreshed_again, "Staging project")
        self.assertNotContains(refreshed_again, "Production project")

    def test_stale_or_unauthorized_selected_project_falls_back_safely(self):
        self.register()
        original = Project.objects.get()
        other = Project.objects.create(
            account=Account.objects.create(name="Other workspace", slug="other"),
            name="Private", slug="private",
        )
        session = self.client.session
        session["hookstride_selected_project"] = str(other.pk)
        session.save()
        page = self.client.get(reverse("console"))
        self.assertContains(page, f"{original.name} project")
        self.assertEqual(
            self.client.session["hookstride_selected_project"], str(original.pk)
        )
        missing = self.client.get(reverse("console"), {"project": str(other.pk)})
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(
            self.client.session["hookstride_selected_project"], str(original.pk)
        )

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
        self.assertNotContains(self.client.get(reverse("console")), endpoint.signing_secret)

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

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    def test_destination_management_edit_pause_ping_and_delete(self, validate_url):
        self.register()
        project = Project.objects.get()
        endpoint = Endpoint.objects.create(
            project=project, name="Initial", url="https://receiver.example/old"
        )
        action = reverse("console-manage-endpoint")
        base = {"project_id": str(project.id), "endpoint_id": str(endpoint.id)}
        response = self.client.post(
            action,
            {**base, "operation": "update", "name": "Updated",
             "url": "https://receiver.example/new"},
        )
        self.assertEqual(response.status_code, 302)
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.name, "Updated")
        self.assertEqual(endpoint.url, "https://receiver.example/new")
        response = self.client.post(action, {**base, "operation": "disable"})
        self.assertEqual(response.status_code, 302)
        endpoint.refresh_from_db()
        self.assertFalse(endpoint.is_active)
        blocked = self.client.post(action, {**base, "operation": "ping"})
        self.assertEqual(blocked.status_code, 200)
        self.assertEqual(Event.objects.count(), 0)
        response = self.client.post(action, {**base, "operation": "enable"})
        self.assertEqual(response.status_code, 302)
        with (
            patch("apps.controlplane.dashboard.deliver_event.delay") as deliver,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(action, {**base, "operation": "ping"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Event.objects.count(), 1)
        deliver.assert_called_once()
        response = self.client.post(action, {**base, "operation": "delete"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Endpoint.objects.filter(pk=endpoint.pk).exists())
        self.assertIn("Pause it instead", response.content.decode())
        unused = Endpoint.objects.create(
            project=project, name="Unused", url="https://receiver.example/unused"
        )
        response = self.client.post(
            action, {"project_id": str(project.id),
                     "endpoint_id": str(unused.pk), "operation": "delete"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Endpoint.objects.filter(pk=unused.pk).exists())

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
            self.client.get(reverse("console"), {"project": str(project.id)}).status_code,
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
