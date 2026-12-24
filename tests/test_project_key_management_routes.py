"""Dedicated project-key resource routes exercise real authentication and tenant binding."""

from base64 import b64encode
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts.models import FailureAlertPreference
from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, APIKey, Endpoint, Project, generate_api_key_material


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=b64encode(b'r' * 32).decode(),
)
class ProjectKeyManagementRoutesTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Owner", slug="resource-owner")
        self.project = Project.objects.create(
            account=self.account, name="Primary", slug="primary", django_admission_epoch=uuid4(),
        )
        self.other = Project.objects.create(
            account=Account.objects.create(name="Other", slug="resource-other"),
            name="Other", slug="other", django_admission_epoch=uuid4(),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Own", url="https://receiver.example.com/hook",
        )
        self.foreign = Endpoint.objects.create(
            project=self.other, name="Foreign", url="https://receiver.example.com/foreign",
        )
        self.root = f"/control/v2/project-api/{self.project.pk}/"
        self.client = APIClient()
    def key(self, scope):
        scopes = [scope] if scope else None
        raw, prefix, digest = generate_api_key_material(scoped=scopes is not None)
        key = APIKey.objects.create(
            project=self.project, name="Test grant", prefix=prefix, key_hash=digest,
            last_four=raw[-4:], scopes=scopes,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        return key

    def test_reads_require_exact_grant_and_project(self):
        for resource, scope in (
            ("destinations", "destinations:read"), ("sources", "sources:read"),
            ("routes", "routes:read"), ("bindings", "routes:read"),
            ("alerts", "alerts:read"), ("usage", "usage:read"),
            ("source-metrics", "metrics:read"),
        ):
            with self.subTest(resource=resource):
                self.key("events:read")
                self.assertEqual(self.client.get(self.root + resource + "/").status_code, 403)
                self.key(scope)
                response = self.client.get(self.root + resource + "/")
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response["Cache-Control"], "private, no-store")
                foreign = f"/control/v2/project-api/{self.other.pk}/{resource}/"
                self.assertEqual(self.client.get(foreign).status_code, 403)

    def test_destination_write_not_read_or_foreign_and_read_not_write(self):
        own = self.root + f"destinations/{self.endpoint.pk}/"
        foreign = self.root + f"destinations/{self.foreign.pk}/"
        self.key("destinations:read")
        self.assertEqual(self.client.get(own).status_code, 200)
        self.assertNotIn("signing_secret", self.client.get(own).data)
        self.assertEqual(self.client.get(foreign).status_code, 404)
        self.assertEqual(
            self.client.patch(own, {"name": "No"}, format="json").status_code, 403,
        )
        self.key("destinations:write")
        self.assertEqual(self.client.get(own).status_code, 403)
        self.assertEqual(
            self.client.patch(foreign, {"name": "No"}, format="json").status_code, 404,
        )
        response = self.client.patch(own, {"name": "Renamed"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.name, "Renamed")
        self.assertEqual(set(response.data), {"id", "updated"})
        with patch("apps.api_keys.project_views.require_reachable_destination"), patch(
            "apps.webhooks.security.socket.getaddrinfo",
            return_value=[(0, 0, 0, "", ("93.184.216.34", 443))],
        ):
            response = self.client.post(
                self.root + "destinations/",
                {"name": "Created", "url": "https://example.com/hook"}, format="json",
            )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIn("signing_secret", response.data)

    def test_source_route_grants_are_independent(self):
        self.key("sources:write")
        response = self.client.post(self.root + "sources/", {
            "provider": "custom", "name": "No route grant",
            "default_destination": str(self.endpoint.pk),
        }, format="json")
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(self.client.get(self.root + "sources/").status_code, 403)
        self.key("routes:write")
        self.assertEqual(self.client.get(self.root + "routes/").status_code, 403)
        self.assertEqual(
            self.client.post(self.root + "sources/", {}, format="json").status_code, 403,
        )
        self.assertEqual(
            self.client.post(self.root + "routes/", {}, format="json").status_code, 400,
        )

    def test_alert_write_only_changes_verified_existing_owner_preference(self):
        owner = get_user_model().objects.create_user(
            username="owner@example.invalid", email="owner@example.invalid",
        )
        AccountMembership.objects.create(account=self.account, user=owner, role="owner")
        url = self.root + "alerts/"
        self.key("alerts:write")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.put(url, {"enabled": True}, format="json").status_code, 404)
        preference = FailureAlertPreference.objects.create(project=self.project, owner=owner)
        self.assertEqual(
            self.client.put(url, {"enabled": True, "recipient": "other@example.invalid"},
                            format="json").status_code, 400,
        )
        response = self.client.put(url, {"enabled": True}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        preference.refresh_from_db()
        self.assertTrue(preference.enabled)
        self.assertEqual(preference.owner, owner)
        self.key("alerts:read")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("recipient_email", response.data)
        self.assertEqual(self.client.put(url, {"enabled": False}, format="json").status_code, 403)

    def test_legacy_control_and_revoked_credentials_deny(self):
        self.key(None)
        self.assertEqual(self.client.get(self.root + "usage/").status_code, 403)
        user = get_user_model().objects.create_user(username="control-owner@example.invalid")
        AccountMembership.objects.create(account=self.account, user=user, role="owner")
        _, token = ControlToken.issue(
            user=user, name="Test control", expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(self.client.get(self.root + "usage/").status_code, 401)
        key = self.key("usage:read")
        key.revoke()
        self.assertEqual(self.client.get(self.root + "usage/").status_code, 401)


    def test_database_rejects_unknown_duplicate_unsorted_or_empty_grants(self):
        for grants in ([], ["*"], ["secrets:rotate"], ["usage:read", "usage:read"],
                       ["usage:read", "alerts:read"], ["alerts:read", None]):
            with self.subTest(grants=grants):
                raw, prefix, digest = generate_api_key_material(scoped=True)
                with self.assertRaises(IntegrityError), transaction.atomic():
                    APIKey.objects.create(
                        project=self.project, name="Invalid", prefix=prefix, key_hash=digest,
                        last_four=raw[-4:], scopes=grants,
                        expires_at=timezone.now() + timedelta(hours=1),
                    )
        self.key("alerts:read")
        self.assertEqual(self.client.get(self.root + "alerts/").status_code, 200)


    def test_native_core_creation_requires_both_source_and_route_grants(self):
        payload = {
            "provider": "github", "name": "Native core", "routing": "rules",
            "default_destination": str(self.endpoint.pk),
            "signing_secret": "fixture-only-native-github-key",
        }
        self.key("sources:write")
        self.assertEqual(
            self.client.post(self.root + "sources/", payload, format="json").status_code, 403,
        )
        raw, prefix, digest = generate_api_key_material(scoped=True)
        key = APIKey.objects.create(
            project=self.project, name="Both native grants", prefix=prefix, key_hash=digest,
            last_four=raw[-4:], scopes=["routes:write", "sources:write"],
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        with (
            patch("apps.ingress.control_api.shopify_ingest_origin",
                  return_value="https://native.example.test"),
            patch("apps.api_keys.project_views.shopify_ingest_origin",
                  return_value="https://native.example.test"),
            patch("apps.ingress.control_api._native_setup",
                  return_value=("https://native.example.test", ("github",))),
        ):
            self.assertEqual(self.client.post(self.root + "sources/", {
                **payload, "default_destination": str(self.foreign.pk),
            }, format="json").status_code, 404)
            created = self.client.post(self.root + "sources/", payload, format="json")
            self.assertEqual(created.status_code, 201, created.data)
            self.assertNotIn("signing_secret", created.data)
            self.assertTrue(IncomingSource.objects.filter(
                pk=created.data["id"], project=self.project, go_managed=True,
            ).exists())
            key.revoke()
            self.assertEqual(
                self.client.post(self.root + "sources/", payload, format="json").status_code, 401,
            )

    def test_managed_source_and_route_mutations_use_real_scoped_records(self):
        with patch("apps.api_keys.project_views.shopify_ingest_origin",
                   return_value="https://api-dev.hookstride.com"), patch(
                       "apps.ingress.control_api.shopify_ingest_origin",
                       return_value="https://api-dev.hookstride.com",
                   ):
            self.key("sources:write")
            created = self.client.post(self.root + "sources/", {
                "provider": "custom", "name": "Managed", "routing": "rules",
            }, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        source = IncomingSource.objects.get(pk=created.data["id"], project=self.project)
        self.assertTrue(source.uses_go)
        source_url = self.root + f"sources/{source.pk}/"
        self.assertEqual(self.client.patch(
            source_url, {"name": "Renamed"}, format="json",
        ).status_code, 200)
        self.key("sources:read")
        records = self.client.get(self.root + "sources/")
        self.assertEqual(records.status_code, 200)
        self.assertNotIn("signing_secret", str(records.data))
        self.key("routes:write")
        route_data = {"source": str(source.pk), "endpoint": str(self.endpoint.pk),
                      "event_pattern": "*", "conditions": {}}
        with patch("apps.ingress.route_lifecycle.uses_go_history", return_value=True), patch(
            "apps.ingress.source_lifecycle._observe", return_value=("active", False),
        ):
            self.assertEqual(self.client.post(
                self.root + "routes/", {**route_data, "endpoint": str(self.foreign.pk)},
                format="json",
            ).status_code, 404)
            result = self.client.post(self.root + "routes/", route_data, format="json")
            self.assertEqual(result.status_code, 201, result.data)
            self.assertTrue(EventRoute.objects.filter(
                pk=result.data["id"], source__project=self.project,
                endpoint__project=self.project,
            ).exists())
            route_url = self.root + f"routes/{result.data['id']}/"
            edited = self.client.patch(route_url, {
                "expected_revision": result.data["publication"]["revision"],
                "event_pattern": "order.*", "conditions": {}, "is_active": True,
            }, format="json")
            self.assertIn(edited.status_code, (200, 202), edited.data)
            # Write grants acknowledge an operation and its revision, but do
            # not disclose a read-only resource representation.
            self.assertNotIn("route", edited.data)
            self.assertEqual(edited.data["id"], result.data["id"])
            self.assertEqual(self.client.get(self.root + "routes/").status_code, 403)
        self.key("routes:read")
        routes = self.client.get(self.root + "routes/")
        self.assertEqual(routes.status_code, 200)
        self.assertEqual(routes.data["routes"][0]["event_pattern"], "order.*")
        self.assertEqual(self.client.patch(route_url, {}, format="json").status_code, 403)
