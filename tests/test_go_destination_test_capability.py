from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.destinations.go_test import go_destination_test_available
from apps.webhooks.models import Account, Project


class DashboardGoTestCapabilityTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="go-test-owner@example.com")
        account = Account.objects.create(name="Go test", slug="go-test")
        self.member = AccountMembership.objects.create(account=account, user=user, role="owner")
        UserMFA.objects.create(user=user, encrypted_secret="test-only", confirmed_at=timezone.now())
        _, token = ControlToken.issue(
            user=user, name="Go test", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.production = Project.objects.create(account=account, name="Prod", slug="prod")

    def _list(self, project):
        return self.client.get(f"/control/v2/projects/{project.pk}/destinations/")

    @patch("apps.destinations.go_test.uses_go_history", return_value=True)
    def test_only_eligible_production_projects_and_roles_advertise_test(self, _):
        self.assertEqual(self._list(self.production)["X-Hookstride-Go-Destination-Test"], "1")
        # The Testing environment is not yet enabled in the database.
        # Check the guard against a future Testing project in memory.
        self.assertFalse(go_destination_test_available(Project(environment=Project.Environment.TESTING)))
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        self.assertEqual(self._list(self.production)["X-Hookstride-Go-Destination-Test"], "0")

    @patch("apps.destinations.go_test.uses_go_history", return_value=False)
    def test_uncommissioned_project_does_not_advertise_test(self, _):
        self.assertEqual(self._list(self.production)["X-Hookstride-Go-Destination-Test"], "0")

    @patch("apps.destinations.go_test.uses_go_history", return_value=True)
    @patch("apps.destinations.go_test._client.post")
    def test_testing_project_cannot_submit_real_go_test(self, post, _):
        # Simulate the future environment without bypassing today's production-only constraint.
        self.production.environment = Project.Environment.TESTING
        with patch("apps.destinations.go_test.get_project_membership",
                   return_value=(self.production, self.member)):
            result = self.client.post(
                f"/control/v2/projects/{self.production.pk}/destinations/{uuid4()}/go-test/",
                {"request_id": str(uuid4())}, format="json",
            )
        self.assertEqual(result.status_code, 404)
        post.assert_not_called()
