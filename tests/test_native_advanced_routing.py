"""Managed typed predicate eligibility must not commission a new provider."""

import base64
import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_inbound_sync import seal_managed_source_projection
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.route_conditions import advanced_route_available
from apps.webhooks.models import Account, Endpoint, Project


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(b"n" * 32).decode(),
    GO_INBOUND_ORIGIN="https://api-dev.hookstride.com",
    GO_NATIVE_SOURCE_PREVIEW_PROVIDER="",
)
class ManagedNativeAdvancedRoutingTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Native routing", slug="native-routing")
        self.project = Project.objects.create(
            account=self.account, name="Native", slug="native",
            django_admission_epoch=uuid4(),
        )
        self.foreign = Project.objects.create(
            account=self.account, name="Other", slug="other",
            django_admission_epoch=uuid4(),
        )
        self.paid = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        self.user = get_user_model().objects.create_user("native-advanced-fixture")
        AccountMembership.objects.create(account=self.account, user=self.user, role="developer")
        _, token = ControlToken.issue(
            user=self.user, name="Native routing fixture",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.destination = Endpoint.objects.create(
            project=self.project, name="Native receiver", url="https://example.test/native",
        )
        self.foreign_destination = Endpoint.objects.create(
            project=self.foreign, name="Other receiver", url="https://example.test/other",
        )
        self.key = b"n" * 32
        self.conditions = {"mode": "all", "rules": [
            {"path": "data.approved", "op": "eq", "value": True},
        ]}

    def source(self, provider, *, project=None, managed=True):
        secret = "fixture-only-" + provider
        if provider == "standard_webhooks":
            secret = "whsec_" + base64.b64encode(b"s" * 32).decode()
        return IncomingSource.objects.create(
            project=project or self.project, name=provider, provider=provider,
            routing="rules", go_managed=managed, signing_secret=secret,
        )

    def test_verified_native_projections_keep_scoped_paid_conditions(self):
        path = f"/control/v2/projects/{self.project.pk}/incoming/routes/"
        for provider in ("checkout", "sumsub", "standard_webhooks"):
            with self.subTest(provider=provider):
                source = self.source(provider)
                request = {
                    "source": str(source.pk), "endpoint": str(self.destination.pk),
                    "event_pattern": "*", "conditions": self.conditions,
                }
                self.assertTrue(advanced_route_available(source))
                self.assertEqual(self.api.post(path, {
                    **request, "endpoint": str(self.foreign_destination.pk),
                }, format="json").status_code, 404)
                created = self.api.post(path, request, format="json")
                self.assertEqual(created.status_code, 201, created.data)
                configs = dict(seal_managed_source_projection(
                    self.project.pk, self.key, fleet=True,
                )[0])
                blob = configs[source.pk]
                aad = f"hookstride:go-inbound:v1:{self.project.pk}:{source.pk}".encode()
                payload = json.loads(AESGCM(self.key).decrypt(blob[:12], blob[12:], aad))
                self.assertEqual(payload["routes"], [{
                    "event_pattern": "*", "destination": str(self.destination.pk),
                    "conditions": self.conditions,
                }])
        self.paid.status = "canceled"
        self.paid.save(update_fields=["status"])
        self.assertFalse(any(advanced_route_available(source) for source in
                             self.project.incoming_sources.all()))
        self.assertEqual(seal_managed_source_projection(
            self.project.pk, self.key, fleet=True,
        )[0], ())

    def test_last_native_route_respects_actual_publishability_after_plan_downgrade(self):
        source = self.source("checkout")
        path = f"/control/v2/projects/{self.project.pk}/incoming/route-lifecycle/"
        request = {"source": str(source.pk), "endpoint": str(self.destination.pk)}

        def published_routes():
            rows, revisions = seal_managed_source_projection(self.project.pk, self.key, fleet=True)
            source.refresh_from_db()
            self.assertEqual(revisions[source.pk], source.updated_at)
            blob = dict(rows)[source.pk]
            aad = f"hookstride:go-inbound:v1:{self.project.pk}:{source.pk}".encode()
            return json.loads(AESGCM(self.key).decrypt(blob[:12], blob[12:], aad))["routes"]

        with patch("apps.ingress.source_lifecycle.go_history._read", return_value={}):
            plain = self.api.post(path, {**request, "event_pattern": "*", "conditions": {}},
                                  format="json")
            self.assertEqual(plain.status_code, 201, plain.data)
            typed = self.api.post(path, {
                **request, "event_pattern": "*", "conditions": self.conditions,
            }, format="json")
            self.assertEqual(typed.status_code, 201, typed.data)
            self.assertEqual(len(published_routes()), 2)
            plain_path = path + f"{plain.data['id']}/"
            typed_path = path + f"{typed.data['id']}/"
            revision = source.updated_at.isoformat()

            self.paid.status = "canceled"
            self.paid.save(update_fields=["status"])
            self.assertEqual(published_routes(), [{
                "event_pattern": "*", "destination": str(self.destination.pk),
            }])
            deleted = self.api.delete(plain_path, {"expected_revision": revision}, format="json")
            self.assertEqual(deleted.status_code, 400, deleted.data)
            paused = self.api.patch(plain_path, {
                "expected_revision": revision, "event_pattern": "*", "conditions": {},
                "is_active": False,
            }, format="json")
            self.assertEqual(paused.status_code, 400, paused.data)
            source.refresh_from_db()
            self.assertEqual(source.updated_at.isoformat(), revision)
            self.assertTrue(source.is_active)
            self.assertTrue(EventRoute.objects.get(pk=plain.data["id"]).is_active)
            self.assertEqual(len(published_routes()), 1)

            # Restoring the plan alone is not enough if a stored typed signature
            # is corrupt. Projection and the lifecycle guard must agree again.
            self.paid.status = "active"
            self.paid.save(update_fields=["status"])
            saved = EventRoute.objects.get(pk=typed.data["id"])
            EventRoute.objects.filter(pk=saved.pk).update(condition_signature="invalid")
            self.assertEqual(len(published_routes()), 1)
            self.assertEqual(self.api.delete(
                plain_path, {"expected_revision": revision}, format="json",
            ).status_code, 400)
            EventRoute.objects.filter(pk=saved.pk).update(condition_signature=saved.condition_signature)
            self.assertEqual(len(published_routes()), 2)
            # A valid typed route on an eligible source really can survive alone.
            deleted = self.api.delete(plain_path, {"expected_revision": revision}, format="json")
            self.assertEqual(deleted.status_code, 202, deleted.data)
            self.assertEqual(published_routes(), [{
                "event_pattern": "*", "destination": str(self.destination.pk),
                "conditions": self.conditions,
            }])
            self.assertEqual(self.api.delete(typed_path, {
                "expected_revision": source.updated_at.isoformat(),
            }, format="json").status_code, 400)

    def test_paused_native_source_cannot_resume_with_only_unpublishable_routes(self):
        source = self.source("checkout")
        path = f"/control/v2/projects/{self.project.pk}/incoming/route-lifecycle/"
        lifecycle = (
            f"/control/v2/projects/{self.project.pk}/incoming/sources/{source.pk}/lifecycle/"
        )
        with (
            patch("apps.ingress.source_lifecycle.go_history._read", return_value={}),
            patch("apps.ingress.control_api._native_setup",
                  return_value=("https://fixture.example.invalid", ("checkout",))),
        ):
            typed = self.api.post(path, {
                "source": str(source.pk), "endpoint": str(self.destination.pk),
                "event_pattern": "*", "conditions": self.conditions,
            }, format="json")
            self.assertEqual(typed.status_code, 201, typed.data)
            self.assertEqual(self.api.patch(lifecycle, {
                "is_active": False,
            }, format="json").status_code, 202)
            source.refresh_from_db()
            paused_revision = source.updated_at
            self.assertFalse(source.is_active)
            self.paid.status = "canceled"
            self.paid.save(update_fields=["status"])
            denied = self.api.patch(lifecycle, {"is_active": True}, format="json")
            self.assertEqual(denied.status_code, 400, denied.data)
            self.assertIn("is_active", denied.data)
            source.refresh_from_db()
            self.assertFalse(source.is_active)
            self.assertEqual(source.updated_at, paused_revision)
            rows, revisions = seal_managed_source_projection(self.project.pk, self.key, fleet=True)
            self.assertNotIn(source.pk, dict(rows))
            self.assertEqual(revisions[source.pk], paused_revision)
            # Test the proposed active state, not the current paused object's
            # eligibility; restoring a paid plan should permit this valid route.
            self.paid.status = "active"
            self.paid.save(update_fields=["status"])
            resumed = self.api.patch(lifecycle, {"is_active": True}, format="json")
            self.assertEqual(resumed.status_code, 202, resumed.data)
            source.refresh_from_db()
            self.assertTrue(source.is_active)
            rows, revisions = seal_managed_source_projection(self.project.pk, self.key, fleet=True)
            self.assertIn(source.pk, dict(rows))
            self.assertEqual(revisions[source.pk], source.updated_at)

    def test_native_global_capability_preserves_plan_and_project_scope(self):
        source = self.source("gitbucket")
        sibling = self.source("gitbucket", project=self.foreign)
        medusa = self.source("medusa_cloud")
        self.assertFalse(advanced_route_available(source))
        independent = Account.objects.create(name="Independent Flex", slug="independent-flex")
        other_project = Project.objects.create(
            account=independent, name="Independent", slug="independent",
            django_admission_epoch=uuid4(),
        )
        ProjectSubscription.objects.create(
            project=other_project, provider="direct", plan_code="flex", status="active",
        )
        other = self.source("gitbucket", project=other_project)
        other_endpoint = Endpoint.objects.create(
            project=other_project, name="Independent receiver", url="https://example.test/independent",
        )
        peer = Account.objects.create(name="Independent Team", slug="independent-team")
        peer_project = Project.objects.create(
            account=peer, name="Peer", slug="peer", django_admission_epoch=uuid4(),
        )
        ProjectSubscription.objects.create(
            project=peer_project, provider="direct", plan_code="team", status="active",
        )
        peer_source = self.source("gitbucket", project=peer_project)
        peer_endpoint = Endpoint.objects.create(
            project=peer_project, name="Peer receiver", url="https://example.test/peer",
        )
        free = Account.objects.create(name="Free workspace", slug="free-workspace")
        free_project = Project.objects.create(
            account=free, name="Free", slug="free", django_admission_epoch=uuid4(),
        )
        free_source = self.source("gitbucket", project=free_project)
        free_endpoint = Endpoint.objects.create(
            project=free_project, name="Free receiver", url="https://example.test/free",
        )
        def create_route(source, endpoint, conditions):
            return self.api.post(f"/control/v2/projects/{source.project_id}/incoming/routes/", {
                "source": str(source.pk), "endpoint": str(endpoint.pk),
                "event_pattern": "gitbucket.event", "conditions": conditions,
            }, format="json")
        with self.settings(GO_NATIVE_SOURCE_PREVIEW_PROVIDER="gitbucket"):
            self.assertTrue(advanced_route_available(source))
            self.assertTrue(advanced_route_available(sibling))
            self.assertTrue(advanced_route_available(other))
            self.assertTrue(advanced_route_available(peer_source))
            self.assertFalse(advanced_route_available(free_source))
            self.assertFalse(advanced_route_available(medusa))
            self.assertEqual(create_route(other, other_endpoint, self.conditions).status_code, 404)
            AccountMembership.objects.create(account=independent, user=self.user, role="developer")
            AccountMembership.objects.create(account=free, user=self.user, role="developer")
            AccountMembership.objects.create(account=peer, user=self.user, role="developer")
            self.assertEqual(create_route(source, other_endpoint, self.conditions).status_code, 404)
            for item, endpoint, conditions in (
                (source, self.destination, self.conditions),
                (sibling, self.foreign_destination, self.conditions),
                (other, other_endpoint, self.conditions),
                (peer_source, peer_endpoint, self.conditions),
                (free_source, free_endpoint, {}),
            ):
                response = create_route(item, endpoint, conditions)
                self.assertEqual(response.status_code, 201, response.data)
                sealed, _ = seal_managed_source_projection(item.project_id, self.key, fleet=True)
                self.assertEqual(set(dict(sealed)), {item.pk})
            denied = create_route(free_source, free_endpoint, self.conditions)
            self.assertEqual(denied.status_code, 403, denied.data)
            first_project = dict(seal_managed_source_projection(
                self.project.pk, self.key, fleet=True,
            )[0])
            self.assertNotIn(medusa.pk, first_project)
        project = Project.objects.create(account=self.account, name="Uncommissioned", slug="not-go")
        native = self.source("checkout", project=project)
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(project.pk)):
            self.assertFalse(advanced_route_available(native))
        with self.settings(WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED=False):
            self.assertFalse(advanced_route_available(self.source("sumsub")))
