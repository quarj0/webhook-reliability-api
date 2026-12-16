"""Protect source credentials in both workspace and project-key APIs."""

import json
import time

from django.test import TestCase, override_settings

from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import AccountMembership
from apps.ingress.models import IncomingSource, new_source_secret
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

    def test_v2_source_rename_is_metadata_only(self):
        source = IncomingSource.objects.create(
            project=self.project, name="Original", provider="custom",
            routing="rules", signing_secret=new_source_secret(),
        )
        secret_before = source.signing_secret
        url = f"/control/v2/projects/{self.project.id}/incoming/sources/{source.pk}/"
        result = self.client.patch(
            url, '{"name":"  Renamed source  "}', content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json(), {"id": str(source.pk), "name": "Renamed source"})
        source.refresh_from_db()
        self.assertEqual(source.name, "Renamed source")
        self.assertEqual(source.signing_secret, secret_before)
        self.assertEqual(source.provider, "custom")
        self.assertEqual(source.routing, "rules")
        self.assertTrue(source.is_active)
        self.assertNotIn("signing_secret", result.json())

        for invalid in ({}, {"name": ""}, {"name": "x" * 121},
                        {"name": "No change", "deduplication": False},
                        {"name": "No change", "is_active": False}):
            with self.subTest(invalid=invalid):
                response = self.client.patch(
                    url, json.dumps(invalid), content_type="application/json",
                    **self.control_auth,
                )
                self.assertEqual(response.status_code, 400, response.content)
        source.refresh_from_db()
        self.assertEqual(source.name, "Renamed source")

    def test_v2_source_rename_requires_membership_and_write_role(self):
        source = IncomingSource.objects.create(
            project=self.project, name="Original", provider="custom",
            routing="rules", signing_secret=new_source_secret(),
        )
        other_user = verified_user(
            email="other-source-owner@example.com", workspace_name="Other Workspace"
        )
        other_account = AccountMembership.objects.get(user=other_user).account
        other_project = Project.objects.create(
            account=other_account, name="Other project", slug="other"
        )
        foreign_source = IncomingSource.objects.create(
            project=other_project, name="Foreign", provider="custom",
            routing="rules", signing_secret=new_source_secret(),
        )
        base = f"/control/v2/projects/{self.project.id}/incoming/sources/"
        payload = '{"name":"Unauthorized"}'
        for url in (
            base + f"{foreign_source.pk}/",
            f"/control/v2/projects/{other_project.id}/incoming/sources/{foreign_source.pk}/",
        ):
            response = self.client.patch(
                url, payload, content_type="application/json", **self.control_auth,
            )
            self.assertEqual(response.status_code, 404, response.content)
        AccountMembership.objects.filter(user=self.user, account=self.project.account).update(
            role=AccountMembership.Role.VIEWER,
        )
        response = self.client.patch(
            base + f"{source.pk}/", payload, content_type="application/json",
            **self.control_auth,
        )
        self.assertEqual(response.status_code, 403, response.content)
        source.refresh_from_db()
        foreign_source.refresh_from_db()
        self.assertEqual(source.name, "Original")
        self.assertEqual(foreign_source.name, "Foreign")
