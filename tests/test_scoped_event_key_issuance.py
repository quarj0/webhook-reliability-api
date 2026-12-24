"""Exercise exact scoped event-key issuance and lifecycle through the real control API."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from apps.api_keys.capabilities import (
    scoped_event_keys_available,
    scoped_go_digest,
    scoped_issuance_configured,
    scoped_resource_keys_available,
)
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, APIKey, Project


@override_settings(
    GO_SCOPED_EVENT_KEYS_ENABLED=True,
    GO_INBOUND_ORIGIN="https://api-dev.hookstride.com/go",
    GO_EVENT_API_ORIGIN="https://api-dev.hookstride.com",
    GO_DASHBOARD_ORIGIN="http://go-dashboard.internal",
    GO_DASHBOARD_READ_TOKEN="whdr_" + "a" * 64,
)
class ScopedEventKeyIssuanceTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="scoped-event-owner@example.invalid")
        account = Account.objects.create(name="Scoped owner", slug="scoped-owner")
        self.project = Project.objects.create(
            account=account, name="Primary", slug="primary",
            django_admission_epoch=uuid4(),
        )
        self.foreign = Project.objects.create(
            account=Account.objects.create(name="Other", slug="other-scoped"),
            name="Other", slug="other",
            django_admission_epoch=uuid4(),
        )
        AccountMembership.objects.create(account=account, user=user, role="owner")
        UserMFA.objects.create(user=user, encrypted_secret="test-only", confirmed_at=timezone.now())
        _, token = ControlToken.issue(
            user=user, name="Scoped test", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.control = APIClient()
        self.control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.root = f"/control/v2/projects/{self.project.pk}/api-keys/"

    def _mock_capability(self, available=True, project=None, project_scopes=False,
                         resource_scopes=False, public_host="api-dev.hookstride.com",
                         private_host="go-dashboard.internal", observed=None, legacy_only=False):
        project = project or self.project
        value = {"available": available, "project": str(project.pk), "protocol": "whrks-v1"}

        def deliver(request):
            if observed is not None:
                observed.append((request.url.host, request.url.path))
            if request.url.host == public_host:
                if request.url.path == "/control/v2/project-api/capability/":
                    return httpx.Response(200, headers={
                        "X-Hookstride-Scoped-Resource-Keys": "whrks-v3",
                    }) if resource_scopes else httpx.Response(503)
                self.assertEqual(request.url.path, "/api/v2/health/")
                return httpx.Response(
                    200, headers={"X-Hookstride-Data-Plane": "go",
                                  "X-Hookstride-Scoped-Event-Keys": "whrks-v1",
                                  **({"X-Hookstride-Scoped-Project-Keys": "whrks-v2"}
                                      if project_scopes or resource_scopes else {}),
                                  **({"X-Hookstride-Scoped-Resource-Keys": "whrks-v3"}
                                      if resource_scopes else {})},
                )
            self.assertEqual(request.url.host, private_host)
            private_path = request.url.path
            receipt_headers = {"X-Hookstride-Data-Plane": "go"}
            prefix = "/internal/v2/scoped-key-capabilities/"
            if private_path.startswith(prefix):
                if legacy_only:
                    return httpx.Response(404, headers=receipt_headers)
                receipt_headers["X-Hookstride-Private-Scoped-Key-V2"] = "1"
                kind = private_path.removeprefix(prefix).removesuffix("/")
                self.assertEqual(kind in {"event", "project", "resource"}, True)
                private_path = "/api/v1/scoped-" + kind + "-key-capability/"
            self.assertEqual(request.headers["X-Hookstride-Project"], str(self.project.pk))
            self.assertTrue(request.headers["Authorization"].startswith("Bearer whdr_"))
            if private_path == "/api/v1/scoped-resource-key-capability/":
                if not resource_scopes:
                    return httpx.Response(404, headers=receipt_headers)
                return httpx.Response(200, json={**value, "protocol": "whrks-v3"},
                                      headers=receipt_headers)
            if private_path == "/api/v1/scoped-project-key-capability/":
                if not (project_scopes or resource_scopes):
                    return httpx.Response(404, headers=receipt_headers)
                return httpx.Response(200, json={**value, "protocol": "whrks-v2"},
                                      headers=receipt_headers)
            self.assertEqual(private_path, "/api/v1/scoped-event-key-capability/")
            return httpx.Response(200, json=value, headers=receipt_headers)

        return patch(
            "apps.api_keys.capabilities._client",
            httpx.Client(transport=httpx.MockTransport(deliver), trust_env=False),
        )

    def test_catalog_issue_rotate_and_revoke_exact_scopes(self):
        with self._mock_capability():
            response = self.control.get(self.root + "scopes/")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data["scoped_issuance_available"])
            self.assertEqual(
                {scope["id"] for scope in response.data["scopes"] if scope["available"]},
                {"events:write", "events:read"},
            )
            response = self.control.post(self.root, {
                "name": "Scoped events", "scopes": ["events:write", "events:read"],
                "expires_days": 30,
            }, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            key = APIKey.objects.get(pk=response.data["api_key"]["id"])
            self.assertEqual(key.scopes, ["events:read", "events:write"])
            self.assertTrue(response.data["key"].startswith("whrks_"))
            self.assertTrue(key.matches(response.data["key"]))
            self.assertTrue(key.masked_key.startswith("whrks_"))
            from apps.webhooks.log_redaction import safe_text
            self.assertNotIn(response.data["key"], safe_text("fixture " + response.data["key"]))

            self.assertNotEqual(
                scoped_go_digest(bytes.fromhex(key.key_hash)), bytes.fromhex(key.key_hash),
            )
            self.assertEqual(response["Cache-Control"], "private, no-store")

            # Control token does not expose raw API key on inventory reread.
            inventory = self.control.get(self.root)
            self.assertNotIn(response.data["key"], str(inventory.data))
            rotation = self.control.post(self.root + f"{key.pk}/rotate/", {}, format="json")
            self.assertEqual(rotation.status_code, 201, rotation.data)
            new = APIKey.objects.get(pk=rotation.data["api_key"]["id"])
            self.assertEqual(new.scopes, key.scopes)
            self.assertNotEqual(key.key_hash, new.key_hash)
            key.refresh_from_db()
            self.assertFalse(key.is_usable())
            with self.assertRaises(PermissionDenied):
                APIKey.issue(
                    project=self.project, name="Wrong", replacing=new,
                    scopes=["events:read"], expires_at=new.expires_at,
                )
            self.assertEqual(self.control.delete(self.root + f"{new.pk}/").status_code, 204)
            new.refresh_from_db()
            self.assertFalse(new.is_usable())

    def test_unavailable_wrong_project_and_unknown_grants_do_not_issue(self):
        for wrong in (False, True):
            with self._mock_capability(available=wrong, project=self.foreign if wrong else None):
                result = self.control.post(
                    self.root, {"name": "Denied", "scopes": ["events:read"]}, format="json",
                )
                self.assertEqual(result.status_code, 400, getattr(result, "data", None))
        with self._mock_capability():
            for grants in ([], ["events:replay"], ["events:read", "events:write", "events:export"],
                           ["events:read", "events:read"], ["*"], None):
                result = self.control.post(
                    self.root, {"name": "Denied", "scopes": grants}, format="json",
                )
                self.assertEqual(result.status_code, 400)
            bad = self.control.post(
                self.root, {"name": "Denied", "scope": ["events:read"]}, format="json",
            )
            self.assertEqual(bad.status_code, 400)
        self.assertFalse(APIKey.objects.filter(project=self.project).exists())

    def test_v2_catalog_issue_rotate_replay_and_metrics_credentials(self):
        with self._mock_capability(project_scopes=True):
            response = self.control.get(self.root + "scopes/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                {scope["id"] for scope in response.data["scopes"] if scope["available"]},
                {"events:read", "events:write", "events:replay", "metrics:read"},
            )
            for grants in (["metrics:read"], ["events:replay"], ["events:write", "metrics:read"]):
                response = self.control.post(
                    self.root, {"name": "Explicit", "scopes": grants}, format="json",
                )
                self.assertEqual(response.status_code, 201, response.data)
                key = APIKey.objects.get(pk=response.data["api_key"]["id"])
                self.assertEqual(key.scopes, sorted(grants))
                rotation = self.control.post(self.root + f"{key.pk}/rotate/", {}, format="json")
                self.assertEqual(rotation.status_code, 201, rotation.data)
                new = APIKey.objects.get(pk=rotation.data["api_key"]["id"])
                self.assertEqual(new.scopes, sorted(grants))
                self.assertEqual(self.control.delete(self.root + f"{new.pk}/").status_code, 204)
            for forbidden in ("alerts:read", "destinations:write", "events:export"):
                response = self.control.post(
                    self.root, {"name": "Denied", "scopes": [forbidden]}, format="json",
                )
                self.assertEqual(response.status_code, 400, response.data)

    def test_grants_are_immutable_on_direct_db_update(self):
        with self._mock_capability():
            key, _ = APIKey.issue(
                project=self.project, name="Read", scopes=["events:read"],
                expires_at=timezone.now() + timedelta(days=30),
            )
        for update in ({"scopes": None}, {"scopes": ["events:write"]}, {"project": self.foreign}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                APIKey.objects.filter(pk=key.pk).update(**update)
        key.refresh_from_db()
        self.assertEqual(key.scopes, ["events:read"])
        self.assertEqual(key.project_id, self.project.pk)

    @override_settings(GO_INBOUND_ORIGIN="https://api.hookstride.com")
    def test_production_never_activates_from_dev_flag(self):
        self.assertFalse(scoped_event_keys_available(self.project))

    def test_all_thirteen_scopes_are_issuable_only_with_exact_v3_receipts(self):
        from apps.api_keys.scopes import SCOPE_DESCRIPTIONS

        requested = list(SCOPE_DESCRIPTIONS)
        with self._mock_capability(project_scopes=True):
            self.assertEqual(self.control.post(self.root, {
                "name": "Blocked", "scopes": requested, "expires_days": 30,
            }, format="json").status_code, 400)
        with self._mock_capability(resource_scopes=True):
            catalog = self.control.get(self.root + "scopes/")
            self.assertEqual(
                {item["id"] for item in catalog.data["scopes"] if item["available"]},
                set(requested),
            )
            response = self.control.post(self.root, {
                "name": "All scopes", "scopes": requested, "expires_days": 30,
            }, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            key = APIKey.objects.get(pk=response.data["api_key"]["id"])
            self.assertEqual(key.scopes, sorted(requested))


    def test_developer_cannot_issue_or_rotate_owner_alert_permissions(self):
        user = get_user_model().objects.create_user(username="developer@example.invalid")
        AccountMembership.objects.create(account=self.project.account, user=user, role="developer")
        UserMFA.objects.create(user=user, encrypted_secret="test-only", confirmed_at=timezone.now())
        _, token = ControlToken.issue(
            user=user, name="Developer test", expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        with self._mock_capability(resource_scopes=True):
            response = client.post(self.root, {
                "name": "Denied", "scopes": ["alerts:write"], "expires_days": 30,
            }, format="json")
            self.assertEqual(response.status_code, 403)
            created = self.control.post(self.root, {
                "name": "Owner", "scopes": ["alerts:write"], "expires_days": 30,
            }, format="json")
            self.assertEqual(created.status_code, 201, created.data)
            key_id = created.data["api_key"]["id"]
            self.assertEqual(
                client.post(self.root + f"{key_id}/rotate/", {}, format="json").status_code, 403,
            )


    @override_settings(
        GO_SCOPED_EVENT_KEYS_ENABLED=False,
        GO_INBOUND_ORIGIN="https://api.hookstride.com/go",
        GO_EVENT_API_ORIGIN="https://api.hookstride.com",
        GO_DASHBOARD_ORIGIN="http://hookstride-prod-managed-go-api-1234abc:8088",
    )
    def test_production_all_scopes_use_only_production_public_and_private_receipts(self):
        from apps.api_keys.scopes import SCOPE_DESCRIPTIONS

        observed = []
        grants = list(SCOPE_DESCRIPTIONS)
        with self._mock_capability(
            resource_scopes=True, public_host="api.hookstride.com",
            private_host="hookstride-prod-managed-go-api-1234abc", observed=observed,
        ):
            self.assertTrue(scoped_issuance_configured())
            self.assertTrue(scoped_resource_keys_available(self.project))
            response = self.control.post(self.root, {
                "name": "Production scopes", "scopes": grants, "expires_days": 30,
            }, format="json")
            self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(observed)
        self.assertNotIn("api-dev.hookstride.com", {host for host, _ in observed})
        self.assertIn(("api.hookstride.com", "/api/v2/health/"), observed)
        self.assertIn(("api.hookstride.com", "/control/v2/project-api/capability/"), observed)

    @override_settings(
        GO_SCOPED_EVENT_KEYS_ENABLED=True,
        GO_INBOUND_ORIGIN="https://api.hookstride.com",
        GO_EVENT_API_ORIGIN="https://api.hookstride.com",
        GO_DASHBOARD_ORIGIN="http://hookstride-prod-managed-go-api-1234abc:8088",
    )
    def test_cross_environment_or_malformed_origins_deny_without_network(self):
        for configuration in (
            {"GO_EVENT_API_ORIGIN": "https://api-dev.hookstride.com"},
            {"GO_EVENT_API_ORIGIN": "https://api.hookstride.com/go"},
            {"GO_DASHBOARD_ORIGIN": "http://go-dashboard.internal"},
            {"GO_DASHBOARD_ORIGIN": "http://hookstride-prod-managed-go-api-1234abc:8089"},
            {"GO_DASHBOARD_ORIGIN": "http://token@hookstride-prod-managed-go-api-1234abc:8088"},
            {"GO_INBOUND_ORIGIN": "https://api.hookstride.com.attacker.invalid"},
            {"GO_INBOUND_ORIGIN": "https://user@api.hookstride.com"},
            {"GO_INBOUND_ORIGIN": "https://api.hookstride.com/api/v2/health/"},
            {
                "GO_INBOUND_ORIGIN": "https://api-dev.hookstride.com/go",
                "GO_EVENT_API_ORIGIN": "https://api-dev.hookstride.com",
            },
        ):
            with self.subTest(configuration=configuration), self.settings(**configuration), patch(
                "apps.api_keys.capabilities._client",
            ) as client:
                self.assertFalse(scoped_resource_keys_available(self.project))
                client.stream.assert_not_called()

    @override_settings(
        GO_SCOPED_EVENT_KEYS_ENABLED=False,
        GO_INBOUND_ORIGIN="https://api.hookstride.com/go",
        GO_EVENT_API_ORIGIN="",
        GO_DASHBOARD_ORIGIN="",
    )
    def test_production_publisher_may_attest_before_public_issuer_commissioning(self):
        self.assertTrue(scoped_issuance_configured())
        with patch("apps.api_keys.capabilities._client") as client:
            self.assertFalse(scoped_resource_keys_available(self.project))
            client.stream.assert_not_called()


    def test_scoped_receipts_use_canonical_private_v2_and_exact_old_go_fallback(self):
        from apps.api_keys.capabilities import scoped_project_keys_available

        for kind, method in (
            ("event", scoped_event_keys_available),
            ("project", scoped_project_keys_available),
            ("resource", scoped_resource_keys_available),
        ):
            for legacy_only in (False, True):
                observed = []
                with self.subTest(kind=kind, legacy_only=legacy_only), self._mock_capability(
                    project_scopes=True, resource_scopes=True, observed=observed,
                    legacy_only=legacy_only,
                ):
                    self.assertTrue(method(self.project))
                private_paths = [
                    path for host, path in observed if host == "go-dashboard.internal"
                ]
                expected = ["/internal/v2/scoped-key-capabilities/" + kind + "/"]
                if legacy_only:
                    expected.append("/api/v1/scoped-" + kind + "-key-capability/")
                self.assertEqual(private_paths, expected)

    def test_canonical_receipt_denial_and_malformed_response_never_downgrade(self):
        marker = {"X-Hookstride-Data-Plane": "go",
                  "X-Hookstride-Private-Scoped-Key-V2": "1"}
        receipt = {"available": True, "project": str(self.project.pk), "protocol": "whrks-v1"}
        canonical = "/internal/v2/scoped-key-capabilities/event/"
        cases = (
            (401, marker, receipt),
            (403, marker, receipt),
            (404, marker, receipt),
            (410, marker, receipt),
            (503, marker, receipt),
            (404, {}, receipt),
            (200, {"X-Hookstride-Data-Plane": "go"}, receipt),
            (200, marker, {**receipt, "available": 1}),
            (200, marker, {**receipt, "project": str(self.foreign.pk)}),
            (200, marker, {**receipt, "protocol": "whrks-v2"}),
            (200, marker, {**receipt, "unexpected": True}),
            (200, marker, {**receipt, "available": False}),
            (200, marker, "malformed JSON"),
            (200, marker, '{"available":true,"available":true}'),
            (200, marker, "x" * 1025),
        )
        for status, headers, body in cases:
            observed = []

            def deliver(request, status=status, headers=headers, body=body, observed=observed):
                observed.append((request.url.host, request.url.path))
                self.assertEqual(request.headers["X-Hookstride-Project"], str(self.project.pk))
                self.assertTrue(request.headers["Authorization"].startswith("Bearer whdr_"))
                if isinstance(body, str):
                    return httpx.Response(status, headers=headers, content=body)
                return httpx.Response(status, headers=headers, json=body)

            with self.subTest(status=status, headers=headers, body_length=len(body)), patch(
                "apps.api_keys.capabilities._client",
                httpx.Client(transport=httpx.MockTransport(deliver), trust_env=False),
            ):
                self.assertFalse(scoped_event_keys_available(self.project))
            self.assertEqual(observed, [("go-dashboard.internal", canonical)])
