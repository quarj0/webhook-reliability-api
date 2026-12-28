"""Check staged permission behavior without opening the issuance fences."""

from unittest.mock import Mock, patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from apps.api_keys.scopes import STAGED_PROJECT_SCOPES, scope_catalog
from apps.webhooks.models import Account, APIKey, Endpoint, Project


@override_settings(WEBHOOK_INGRESS_ENABLED=True, LEGACY_WEBHOOK_API_ENABLED=True)
class StagedProjectPermissionTests(TestCase):
    def setUp(self):
        self.project = self._project("own")
        self.other_project = self._project("other")
        self.endpoint = self._endpoint(self.project)
        self.other_endpoint = self._endpoint(self.other_project)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer whrk_fixture_only")

    def _project(self, slug):
        account = Account.objects.create(name=slug, slug=slug)
        return Project.objects.create(account=account, name=slug, slug=slug)

    def _endpoint(self, project):
        return Endpoint.objects.create(
            project=project, name="Scope fixture", url="https://example.com/hooks",
        )

    def _with_scopes(self, scope, method, url, body=None):
        self.client.credentials(HTTP_AUTHORIZATION=(
            "Bearer whrks_" + "a" * 16 + "_" + "b" * 43
            if scope else "Bearer whrk_fixture_only"
        ))
        key = Mock(
            scopes=[scope] if scope else None,
            project_id=self.project.pk,
            project=self.project,
            last_used_at=timezone.now(),
        )
        with patch("apps.webhooks.authentication.APIKey.objects") as objects:
            objects.select_related.return_value.get.return_value = key
            return getattr(self.client, method)(url, data=body, format="json")

    def test_rotation_uses_separate_grant_and_project(self):
        own = f"/api/v1/endpoints/{self.endpoint.id}/rotate-secret/"
        other = f"/api/v1/endpoints/{self.other_endpoint.id}/rotate-secret/"
        self.assertEqual(self._with_scopes("destinations:write", "post", own).status_code, 403)
        self.assertEqual(self._with_scopes("secrets:rotate", "post", other).status_code, 404)
        self.assertEqual(self._with_scopes("secrets:rotate", "post", own).status_code, 200)
        self.assertEqual(self._with_scopes(None, "post", own).status_code, 200)

    def test_transform_only_allows_payload_changes_and_own_destination(self):
        own = f"/api/v1/destinations/{self.endpoint.id}/delivery/"
        other = f"/api/v1/destinations/{self.other_endpoint.id}/delivery/"
        payload = {"payload_format": "envelope"}
        self.assertEqual(
            self._with_scopes("destinations:write", "patch", own, payload).status_code, 403,
        )
        self.assertEqual(
            self._with_scopes("transforms:write", "patch", other, payload).status_code, 404,
        )
        self.assertEqual(
            self._with_scopes("transforms:write", "patch", own, payload).status_code, 200,
        )
        self.assertEqual(
            self._with_scopes(
                "transforms:write", "patch", own, {**payload, "auth_mode": "signed"},
            ).status_code, 403,
        )

    def test_staged_grants_are_not_advertised_or_issued(self):
        catalog = scope_catalog()
        self.assertFalse(catalog["scoped_issuance_available"])
        self.assertTrue(STAGED_PROJECT_SCOPES.isdisjoint(s["id"] for s in catalog["scopes"]))
        for scope in STAGED_PROJECT_SCOPES:
            with self.subTest(scope=scope), self.assertRaises(PermissionDenied):
                APIKey.issue(project=self.project, name="Fixture", scopes=[scope])
