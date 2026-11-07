"""Protect source credentials in both workspace and project-key APIs."""

import json
import time

from django.test import TestCase, override_settings

from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import AccountMembership
from apps.ingress.models import IncomingMessage, IncomingSource
from apps.security.mfa import _totp, check_code, start_enrollment
from apps.security.passwordless import verified_user
from apps.webhooks.models import APIKey, Project


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class CustomSourceSecretSecurityTests(TestCase):
    def setUp(self):
        self.user = verified_user(
            email="incoming-security@example.com", workspace_name="Workflow Workspace"
        )
        _, secret = start_enrollment(self.user)
        check_code(self.user, _totp(secret, int(time.time()) // 30), enrolling=True)
        account = AccountMembership.objects.get(user=self.user).account
        self.project = Project.objects.create(
            account=account, name="Staging", slug="staging"
        )
        _, control = _issue_control_token(
            self.user, name="Verified dashboard", mfa_verified=True
        )
        _, api_key = APIKey.issue(project=self.project, name="Staging API key")
        self.control_auth = {"HTTP_AUTHORIZATION": "Bearer " + control}
        self.api_auth = {"HTTP_AUTHORIZATION": "Bearer " + api_key}
        self.control_url = f"/control/v1/projects/{self.project.id}/incoming/sources/"

    def test_dashboard_rejects_user_supplied_custom_secret(self):
        response = self.client.post(
            self.control_url,
            json.dumps(
                {
                    "name": "Task sender",
                    "provider": "custom",
                    "routing": "rules",
                    "signing_secret": "weak",
                }
            ),
            content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("signing_secret", response.json())

    def test_dashboard_issues_random_custom_secret_only_on_creation(self):
        payload = '{"name":"IoT gateway","provider":"custom","routing":"rules"}'
        created = self.client.post(
            self.control_url,
            payload,
            content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.assertGreaterEqual(len(created.json()["signing_secret"]), 48)
        listed = self.client.get(self.control_url, **self.control_auth)
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn("signing_secret", listed.json()["sources"][0])

    def test_project_key_api_also_rejects_weak_custom_secret(self):
        response = self.client.post(
            "/api/v1/sources/",
            '{"name":"Task sender","provider":"custom","routing":"rules",'
            '"signing_secret":"weak"}',
            content_type="application/json",
            **self.api_auth,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("signing_secret", response.json())

    def test_scoped_source_read_update_and_delete(self):
        created = self.client.post(
            self.control_url,
            '{"name":"Worker","provider":"custom","routing":"rules"}',
            content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(created.status_code, 201)
        source_id = created.json()["id"]
        detail = self.control_url + source_id + "/"
        read = self.client.get(detail, **self.control_auth)
        self.assertEqual(read.status_code, 200)
        self.assertNotIn("signing_secret", read.json())

        update = self.client.patch(
            detail,
            json.dumps({"name": "Updated receiver", "is_active": False}),
            content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(update.status_code, 200, update.content)
        self.assertEqual(update.json()["name"], "Updated receiver")
        self.assertFalse(update.json()["is_active"])
        self.assertNotIn("signing_secret", update.json())
        self.assertEqual(
            self.client.patch(
                detail, json.dumps({"provider": "github"}),
                content_type="application/json", **self.control_auth,
            ).status_code,
            400,
        )
        deleted = self.client.delete(detail, **self.control_auth)
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["deleted"])
        self.assertFalse(IncomingSource.objects.filter(pk=source_id).exists())

    def test_delete_preserves_incoming_delivery_history(self):
        created = self.client.post(
            self.control_url,
            '{"name":"Sender","provider":"custom","routing":"rules"}',
            content_type="application/json",
            **self.control_auth,
        )
        source = IncomingSource.objects.get(pk=created.json()["id"])
        IncomingMessage.objects.create(
            source=source, external_id="event-1", event_type="order.created",
            payload={"private": "never"}, content_hash="a" * 64,
        )
        detail = self.control_url + str(source.pk) + "/"
        result = self.client.delete(detail, **self.control_auth)
        self.assertEqual(result.status_code, 409)
        self.assertTrue(IncomingSource.objects.filter(pk=source.pk).exists())
        disabled = self.client.patch(
            detail, json.dumps({"is_active": False}),
            content_type="application/json", **self.control_auth,
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["is_active"])

    def test_viewer_cannot_change_connection(self):
        created = self.client.post(
            self.control_url,
            '{"name":"Sender","provider":"custom","routing":"rules"}',
            content_type="application/json",
            **self.control_auth,
        )
        detail = self.control_url + created.json()["id"] + "/"
        membership = AccountMembership.objects.get(
            account=self.project.account, user=self.user
        )
        membership.role = AccountMembership.Role.VIEWER
        membership.save(update_fields=["role"])
        self.assertEqual(
            self.client.get(detail, **self.control_auth).status_code, 200
        )
        self.assertEqual(
            self.client.patch(
                detail, '{"name":"No"}', content_type="application/json",
                **self.control_auth,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(detail, **self.control_auth).status_code, 403
        )



    def test_configured_stripe_source_can_be_paused_and_resumed(self):
        created = self.client.post(
            self.control_url,
            json.dumps({
                "name": "Stripe webhook",
                "provider": "stripe",
                "routing": "rules",
                "signing_secret": "whsec_configured_test_only",
            }),
            content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(created.status_code, 201, created.content)
        detail = self.control_url + created.json()["id"] + "/"
        paused = self.client.patch(
            detail, '{"is_active":false}',
            content_type="application/json", **self.control_auth,
        )
        self.assertEqual(paused.status_code, 200)
        self.assertFalse(paused.json()["is_active"])
        resumed = self.client.patch(
            detail, '{"is_active":true}',
            content_type="application/json", **self.control_auth,
        )
        self.assertEqual(resumed.status_code, 200, resumed.content)
        self.assertTrue(resumed.json()["is_active"])
        self.assertNotIn("signing_secret", resumed.json())

        unconfigured = self.client.post(
            self.control_url,
            '{"name":"New Stripe","provider":"stripe","routing":"rules"}',
            content_type="application/json", **self.control_auth,
        )
        self.assertEqual(unconfigured.status_code, 201, unconfigured.content)
        self.assertFalse(unconfigured.json()["is_active"])
        not_ready = self.client.patch(
            self.control_url + unconfigured.json()["id"] + "/",
            '{"is_active":true}',
            content_type="application/json", **self.control_auth,
        )
        self.assertEqual(not_ready.status_code, 400)
