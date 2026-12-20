from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, APIKey, Project


class DeliverySecurityPostureTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="posture-owner@example.com")
        self.account = Account.objects.create(name="Posture owner", slug="posture-owner")
        AccountMembership.objects.create(account=self.account, user=user, role="owner")
        UserMFA.objects.create(user=user, encrypted_secret="test-only", confirmed_at=timezone.now())
        _, token = ControlToken.issue(
            user=user, name="Posture test", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.project = Project.objects.create(account=self.account, name="Production", slug="prod")

    @staticmethod
    def url(project):
        return f"/control/v2/projects/{project.pk}/delivery-security/"

    def test_policy_is_read_only_and_not_runtime_attestation(self):
        result = self.client.get(self.url(self.project))
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data, {
            "project_id": str(self.project.pk),
            "environment": "production",
            "policy_version": 1,
            "public_destination_policy": "required",
            "diagnostic_redaction_policy": "required",
            "runtime_verification": "not_attested",
        })
        self.assertEqual(self.client.post(self.url(self.project), {}).status_code, 405)

    def test_scope_and_environment_are_bound_to_the_project(self):
        other = Account.objects.create(name="Other", slug="other-posture")
        hidden = Project.objects.create(account=other, name="Other", slug="other")
        self.assertEqual(self.client.get(self.url(hidden)).status_code, 404)
        testing = Project.objects.create(
            account=self.account, name="Testing", slug="testing",
            environment=Project.Environment.TESTING,
        )
        result = self.client.get(self.url(testing))
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["project_id"], str(testing.pk))
        self.assertEqual(result.data["environment"], "testing")

    def test_project_api_key_cannot_read_control_plane_policy(self):
        _, raw = APIKey.issue(project=self.project, name="Legacy")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertIn(client.get(self.url(self.project)).status_code, (401, 403))
