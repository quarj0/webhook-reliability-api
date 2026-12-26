from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.events.go_history import GoHistoryUnavailable
from apps.webhooks.models import Account, APIKey, Project


def path(project):
    return f"/control/v2/projects/{project.pk}/delivery-security/"


class DeliverySecurityPostureTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="posture-user@example.com")
        self.account = Account.objects.create(name="Posture owner", slug="posture-owner")
        self.membership = AccountMembership.objects.create(
            account=self.account, user=user, role="viewer"
        )
        self.token, token = ControlToken.issue(
            user=user,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.project = Project.objects.create(account=self.account, name="Production", slug="prod")

    def test_policy_is_read_only_and_uncommissioned_not_attested(self):
        with patch("apps.events.go_history._read") as read:
            result = self.client.get(path(self.project))
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(
                result.data,
                {
                    "project_id": str(self.project.pk),
                    "environment": "production",
                    "policy_version": 1,
                    "public_destination_policy": "required",
                    "diagnostic_redaction_policy": "required",
                    "runtime_verification": "not_attested",
                    "observed_at": None,
                },
            )
            self.assertEqual(result["Cache-Control"], "private, no-store")
            self.assertEqual(self.client.post(path(self.project), {}).status_code, 405)
            self.assertEqual(self.client.patch(path(self.project), {}).status_code, 405)
            self.assertEqual(self.client.delete(path(self.project)).status_code, 405)
            self.assertEqual(
                self.client.get(path(self.project) + "?project=other").status_code, 400
            )
            read.assert_not_called()

    def test_exact_project_role_membership_and_testing_scope(self):
        other = Account.objects.create(name="Other", slug="other-posture")
        hidden = Project.objects.create(account=other, name="Other", slug="other")
        testing = uuid4()
        with patch("apps.events.go_history._read") as read:
            self.assertEqual(APIClient().get(path(self.project)).status_code, 401)
            self.assertEqual(self.client.get(path(hidden)).status_code, 404)
            self.assertEqual(
                self.client.get(f"/control/v2/projects/{testing}/delivery-security/").status_code,
                404,
            )
            self.project.is_active = False
            self.project.save(update_fields=["is_active"])
            self.assertEqual(self.client.get(path(self.project)).status_code, 404)
            self.project.is_active = True
            self.project.save(update_fields=["is_active"])
            self.membership.is_active = False
            self.membership.save(update_fields=["is_active"])
            self.assertEqual(self.client.get(path(self.project)).status_code, 404)
            read.assert_not_called()

    def test_project_api_key_cannot_read_control_plane_policy(self):
        _, raw = APIKey.issue(project=self.project, name="Legacy")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertIn(client.get(path(self.project)).status_code, (401, 403))

    def test_recent_worker_observation_exact_handoff_and_safe_unknown(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        receipt = {
            "project": str(self.project.pk),
            "environment": "production",
            "runtime_verification": "recent_worker_observation",
            "observed_at": timezone.now().isoformat(),
        }
        with patch("apps.events.go_history._read", return_value=receipt) as read:
            result = self.client.get(path(self.project))
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["runtime_verification"], "recent_worker_observation")
            self.assertEqual(result.data["observed_at"], receipt["observed_at"])
            read.assert_called_once_with(
                self.project,
                "delivery-security/",
                {"handoff": str(self.project.django_admission_epoch)},
            )
            self.assertEqual(
                self.project.django_admission_epoch,
                Project.objects.get(pk=self.project.pk).django_admission_epoch,
            )
        malformed = [
            {**receipt, "project": str(uuid4())},
            {**receipt, "environment": "testing"},
            {**receipt, "runtime_verification": "fleet_verified"},
            {
                **receipt,
                "observed_at": (timezone.now() - timedelta(minutes=15, seconds=1)).isoformat(),
            },
            {**receipt, "observed_at": (timezone.now() + timedelta(hours=1)).isoformat()},
            {**receipt, "network_range": "secret"},
            {**receipt, "observed_at": "invalid"},
            {**receipt, "observed_at": None},
        ]
        for value in malformed:
            with patch("apps.events.go_history._read", return_value=value):
                result = self.client.get(path(self.project))
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.data["runtime_verification"], "not_attested")
                self.assertIsNone(result.data["observed_at"])
                self.assertNotIn("network_range", result.data)
        with patch("apps.events.go_history._read", side_effect=GoHistoryUnavailable):
            result = self.client.get(path(self.project))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["runtime_verification"], "not_attested")

    def test_membership_revoked_during_private_receipt_read_is_not_disclosed(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])

        def revoked(*args, **kwargs):
            AccountMembership.objects.filter(pk=self.membership.pk).update(is_active=False)
            return {
                "project": str(self.project.pk),
                "environment": "production",
                "runtime_verification": "recent_worker_observation",
                "observed_at": timezone.now().isoformat(),
            }

        with patch("apps.events.go_history._read", side_effect=revoked):
            result = self.client.get(path(self.project))
        self.assertEqual(result.status_code, 404)
        self.assertNotIn("recent_worker_observation", str(result.data))
