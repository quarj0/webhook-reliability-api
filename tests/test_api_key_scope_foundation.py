"""Scope contracts must fail closed without granting new privileges."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from apps.api_keys.scopes import require_django_key_scope, scope_catalog
from apps.billing.workspace_entitlements import workspace_project_allowance
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, APIKey, Project


class ScopePolicyTests(SimpleTestCase):
    def test_read_and_write_are_distinct_and_unknown_routes_denied(self):
        require_django_key_scope(
            ["events:read"], route_name="event-list-create", method="GET",
        )
        require_django_key_scope(
            ["events:read"], route_name="event-list-create", method="HEAD",
        )
        for route, method in (
            ("event-list-create", "POST"), ("event-replay", "POST"),
            ("endpoint-rotate-secret", "POST"), ("control-me", "GET"),
            ("unmapped", "GET"),
        ):
            with self.subTest(route=route, method=method), self.assertRaises(PermissionDenied):
                require_django_key_scope(["events:read"], route_name=route, method=method)

    def test_invalid_grants_fail_closed(self):
        for scopes in (
            [], ["unknown"], ["*"], ["full_project_access"],
            ["events:read", "events:read"], "events:read",
        ):
            with self.subTest(scopes=scopes), self.assertRaises(PermissionDenied):
                require_django_key_scope(scopes, route_name="event-detail", method="GET")
        require_django_key_scope(None, route_name="unmapped", method="GET")

    def test_catalog_never_advertises_unenforced_grants(self):
        catalog = scope_catalog()
        self.assertFalse(catalog["scoped_issuance_available"])
        self.assertTrue(catalog["scopes"])
        self.assertFalse(any(scope["available"] for scope in catalog["scopes"]))
        self.assertEqual(catalog["full_project_access"]["label"], "Full project access")
        self.assertEqual(len(catalog["scopes"]), 13)
        self.assertEqual(len({scope["title"] for scope in catalog["scopes"]}), 13)
        self.assertTrue(all(scope["group"] and scope["title"] for scope in catalog["scopes"]))
        self.assertNotIn("*", {scope["id"] for scope in catalog["scopes"]})


class ScopeContractTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="scope-owner@example.com")
        self.account = Account.objects.create(name="Scope owner", slug="scope-owner")
        self.project = Project.objects.create(account=self.account, name="Primary", slug="primary")
        AccountMembership.objects.create(account=self.account, user=user, role="owner")
        UserMFA.objects.create(
            user=user, encrypted_secret="test-only", confirmed_at=timezone.now(),
        )
        _, token = ControlToken.issue(
            user=user, name="Scope test", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.root = f"/control/v2/projects/{self.project.pk}/api-keys/"

    def test_scoped_issuance_cannot_silently_create_legacy_key(self):
        response = self.client.get(self.root + "scopes/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["scoped_issuance_available"])
        for scopes in ([], ["invalid"], ["*"], ["full_project_access"], ["events:read"], None):
            with self.subTest(scopes=scopes):
                result = self.client.post(
                    self.root, {"name": "Restricted", "scopes": scopes}, format="json",
                )
                self.assertEqual(result.status_code, 400, result.data)
        self.assertFalse(APIKey.objects.filter(project=self.project).exists())

    def test_database_prevents_premature_scoped_key_activation(self):
        key, _ = APIKey.issue(project=self.project, name="Legacy")
        with self.assertRaises(IntegrityError), transaction.atomic():
            APIKey.objects.filter(pk=key.pk).update(scopes=["events:read"])
        key.refresh_from_db()
        self.assertIsNone(key.scopes)

    def test_project_capacity_counts_each_environment_separately(self):
        self.assertEqual(workspace_project_allowance(self.account.pk).active, 1)
        self.assertEqual(
            workspace_project_allowance(
                self.account.pk, environment=Project.Environment.TESTING,
            ).active,
            0,
        )
        with self.assertRaises(ValueError):
            workspace_project_allowance(self.account.pk, environment="unknown")
