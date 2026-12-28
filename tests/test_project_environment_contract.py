"""Control API environment identity without activating unisolated execution."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, Project


class ProjectEnvironmentContractTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="env-owner@example.com")
        self.account = Account.objects.create(name="Owner", slug="env-owner")
        foreign = Account.objects.create(name="Foreign", slug="env-foreign")
        AccountMembership.objects.create(account=self.account, user=user, role="owner")
        UserMFA.objects.create(
            user=user, encrypted_secret="test-only", confirmed_at=timezone.now(),
        )
        self.project = Project.objects.create(
            account=self.account, name="Existing", slug="existing",
        )
        self.foreign = Project.objects.create(
            account=foreign, name="Foreign", slug="foreign",
        )
        _, token = ControlToken.issue(
            user=user, name="Environment contract test",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.url = "/control/v2/projects/"

    def test_default_and_explicit_production_list_are_tenant_scoped(self):
        for params in ({}, {"environment": "production"}):
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response["X-Hookstride-Project-Environment"], "v1:production")
                self.assertEqual(response["Cache-Control"], "private, no-store")
                self.assertEqual(
                    [(str(row["id"]), row["environment"]) for row in response.data],
                    [(str(self.project.pk), "production")],
                )

    def test_project_reports_are_opt_in_and_scoped(self):
        from apps.ingress.models import IncomingSource
        from apps.webhooks.models import APIKey, Endpoint, UsageMonthly
        from apps.webhooks.usage import current_period_start

        self.assertNotIn("report", self.client.get(self.url).data[0])
        for project in (self.project, self.foreign):
            Endpoint.objects.create(project=project, name="Receiver", url="https://example.org/")
            with self.settings(
                WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
            ):
                IncomingSource.objects.create(
                    project=project, name="Source", provider="stripe",
                    signing_secret="fixture-only",
                )
            UsageMonthly.objects.create(
                project=project, period_start=current_period_start(),
                events_ingested=3, go_events_ingested=7,
            )
        for i, expiry in enumerate((None, timezone.now() - timedelta(days=1))):
            APIKey.objects.create(
                project=self.project, prefix=f"fixture{i}", key_hash=f"fixture{i}",
                expires_at=expiry,
            )
        result = self.client.get(self.url, HTTP_X_HOOKSTRIDE_PROJECT_REPORT="1")
        self.assertEqual(len(result.data), 1)
        self.assertEqual(result.data[0]["report"], {
            "events": 10, "destinations": 1, "sources": 1, "active_keys": 1,
            "synced_at": None,
        })

    def test_testing_list_never_falls_back_to_production(self):
        response = self.client.get(self.url, {"environment": "testing"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, [])
        self.assertEqual(response["X-Hookstride-Project-Environment"], "v1:testing")
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_receipt_requires_successful_authorization_and_unambiguous_environment(self):
        header = "X-Hookstride-Project-Environment"
        anonymous = APIClient().get(
            self.url, {"environment": "production"},
            HTTP_X_HOOKSTRIDE_PROJECT_ENVIRONMENT="v1:production",
        )
        self.assertEqual(anonymous.status_code, 401)
        self.assertNotIn(header, anonymous)
        testing = self.client.get(
            self.url, {"environment": "testing"},
            HTTP_X_HOOKSTRIDE_PROJECT_ENVIRONMENT="v1:production",
        )
        self.assertEqual(testing.status_code, 200)
        self.assertEqual(testing.data, [])
        self.assertEqual(testing[header], "v1:testing")
        duplicate = self.client.get(self.url + "?environment=production&environment=testing")
        self.assertEqual(duplicate.status_code, 400)
        self.assertNotIn(header, duplicate)
        # Revoked membership must never leak the previously authorized project,
        # even with the same valid account credential and requested environment.
        AccountMembership.objects.filter(account=self.account).update(is_active=False)
        result = self.client.get(self.url, {"environment": "production"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data, [])
        self.assertEqual(result[header], "v1:production")

    def test_unknown_environment_fails_validation(self):
        response = self.client.get(self.url, {"environment": "invalid"})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertNotIn("X-Hookstride-Project-Environment", response)
        response = self.client.post(
            self.url,
            {"account_id": str(self.account.pk), "name": "New", "environment": "invalid"},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.data)

    def test_testing_creation_does_not_create_production_project(self):
        response = self.client.post(
            self.url,
            {"account_id": str(self.account.pk), "name": "Testing", "environment": "testing"},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(response.data["code"], "PROJECT_ENVIRONMENT_UNAVAILABLE")
        self.assertEqual(Project.objects.filter(account=self.account).count(), 1)

    def test_detail_reports_persisted_environment_and_rejects_changes(self):
        url = f"{self.url}{self.project.pk}/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["environment"], "production")
        response = self.client.patch(url, {"environment": "testing"}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.project.refresh_from_db()
        self.assertEqual(self.project.environment, Project.Environment.PRODUCTION)
        self.assertEqual(self.client.get(f"{self.url}{self.foreign.pk}/").status_code, 404)
