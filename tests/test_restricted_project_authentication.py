"""Exercise project-key authentication at the real legacy HTTP route boundary."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.webhooks.models import (
    Account,
    APIKey,
    Endpoint,
    Event,
    Project,
    generate_api_key_material,
)


@override_settings(LEGACY_WEBHOOK_API_ENABLED=True)
class RestrictedProjectAuthenticationTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Scope auth", slug="scope-auth")
        self.project = Project.objects.create(
            account=account, name="Project", slug="project", django_admission_epoch=uuid4(),
        )
        self.keys = {}
        for scope in ("events:read", "events:write"):
            token, prefix, digest = generate_api_key_material(scoped=True)
            key = APIKey.objects.create(
                project=self.project, name=scope, prefix=prefix, key_hash=digest,
                last_four=token[-4:], scopes=[scope],
                expires_at=timezone.now() + timedelta(minutes=5),
            )
            self.keys[scope] = (key, token)
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/webhooks",
        )
        self.event = Event.objects.create(
            endpoint=self.endpoint, event_type="scope.test", payload={"marker": "private"},
            status=Event.Status.FAILED,
        )
        self.client = APIClient()
    def request_as(self, scopes, method, path, data=None):
        key, token = self.keys[scopes[0]]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        if len(scopes) == 1:
            return getattr(self.client, method)(path, data=data, format="json")
        # An invalid scope array cannot enter the real database. A transient
        # model simulates corrupted input solely for the defense-in-depth check.
        key.scopes = scopes
        try:
            with patch("apps.webhooks.authentication.APIKey.objects.select_related") as query:
                query.return_value.get.return_value = key
                return getattr(self.client, method)(path, data=data, format="json")
        finally:
            key.refresh_from_db()

    def test_route_scope_permissions_and_tenant_boundary(self):
        detail = f"/api/v1/events/{self.event.pk}/"
        result = self.request_as(["events:read"], "get", detail)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["payload"], {"marker": "private"})
        for path in ("/api/v1/stats/", "/api/v1/usage/", "/api/v1/endpoints/"):
            response = self.request_as(["events:read"], "get", path)
            self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(
            self.request_as(["events:write"], "get", detail).status_code, 403,
        )
        self.assertEqual(
            self.request_as(["events:read"], "post", detail + "replay/").status_code, 403,
        )
        self.assertEqual(
            self.request_as(["events:read"], "get", f"/api/v1/events/{uuid4()}/").status_code,
            404,
        )
        self.assertEqual(
            self.request_as(["events:read", "unknown"], "get", detail).status_code, 403,
        )
        self.keys["events:read"][0].revoke()
        self.assertEqual(
            self.request_as(["events:read"], "get", detail).status_code, 401,
        )
