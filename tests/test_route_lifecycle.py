import base64
import json
from datetime import timedelta
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_inbound_sync import seal_managed_source_projection
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(b"r" * 32).decode(),
)
class RouteLifecycleTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Route QA", slug="route-qa")
        self.project = Project.objects.create(account=account, name="Dev", slug="route-dev")
        self.other = Project.objects.create(account=account, name="Other", slug="route-other")
        self.member = AccountMembership.objects.create(
            account=account, user=get_user_model().objects.create_user("route-lifecycle"),
            role="developer",
        )
        _, token = ControlToken.issue(
            user=self.member.user, name="Routing QA",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.source = IncomingSource.objects.create(
            project=self.project, provider="custom", name="Source", routing="rules",
            signing_secret="fixture-scope-secret", go_managed=True,
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.test/receiver",
        )
        self.foreign = Endpoint.objects.create(
            project=self.other, name="Other", url="https://example.test/other",
        )
        self.subscription = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        self.path = f"/control/v2/projects/{self.project.pk}/incoming/route-lifecycle/"
        self.conditions = {
            "mode": "any", "rules": [
                {"path": "data.paid", "op": "eq", "value": True},
                {"path": "data.override", "op": "exists"},
            ],
        }
        self.data = {
            "source": str(self.source.pk), "endpoint": str(self.endpoint.pk),
            "event_pattern": "order.*", "conditions": self.conditions,
        }

    def projection(self, route_count):
        self.source.refresh_from_db()
        rows, revisions = seal_managed_source_projection(self.project.pk, b"p" * 32)
        self.assertEqual(revisions[self.source.pk], self.source.updated_at)
        encrypted = dict(rows)[self.source.pk]
        aad = f"hookstride:go-inbound:v1:{self.project.pk}:{self.source.pk}".encode()
        projection = json.loads(AESGCM(b"p" * 32).decrypt(encrypted[:12], encrypted[12:], aad))
        self.assertEqual(len(projection["routes"]), route_count)
        return projection["routes"]

    @override_settings(HOOKSTRIDE_TEAM_ACTIVE_ROUTE_LIMIT=0)
    def test_paused_source_can_prepare_first_default_without_active_delivery(self):
        self.source.is_active = False
        self.source.save(update_fields=["is_active"])
        data = {
            "source": str(self.source.pk), "endpoint": str(self.endpoint.pk),
            "event_pattern": "*", "conditions": {},
        }
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            self.assertEqual(self.api.post(self.path, data, format="json").status_code, 400)
            foreign = self.api.post(self.path, {
                **data, "endpoint": str(self.foreign.pk), "source_default": True,
            }, format="json")
            self.assertEqual(foreign.status_code, 404)
            created = self.api.post(self.path, {
                **data, "source_default": True,
            }, format="json")
            self.assertEqual(created.status_code, 201, created.data)
            self.assertTrue(created.data["route"]["is_source_default"])
            self.source.refresh_from_db()
            self.assertFalse(self.source.is_active)
            duplicate = self.api.post(self.path, {
                **data, "source_default": True,
            }, format="json")
            self.assertEqual(duplicate.status_code, 400)

    def test_management_mutations_acknowledge_exact_projection_and_preserve_scope(self):
        def pending(*args, **kwargs):
            return {
                "project": str(self.project.pk), "source": str(self.source.pk),
                "revision": "2026-01-01T00:00:00+00:00", "published": True,
                "paused": False, "has_history": False,
            }

        with (
            self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)),
            patch("apps.ingress.source_lifecycle.go_history._read_v3", side_effect=pending),
        ):
            before = self.source.updated_at
            created = self.api.post(self.path, self.data, format="json")
            self.assertEqual(created.status_code, 201, created.data)
            self.assertFalse(created.data["publication"]["acknowledged"])
            route = EventRoute.objects.get(pk=created.data["id"])
            self.source.refresh_from_db()
            self.assertGreater(self.source.updated_at, before)
            self.assertEqual(route.event_pattern, "")
            self.assertEqual(route.condition_pattern, "order.*")
            self.assertEqual(self.projection(1)[0]["conditions"], self.conditions)
            rev = created.data["publication"]["revision"]
            self.assertEqual(self.api.get(self.path).data["routes"][0]["source_revision"], rev)
            route_path = self.path + f"{route.pk}/"
            updated = {
                "expected_revision": rev, "event_pattern": "invoice.*", "conditions": {},
                "is_active": True,
            }
            self.assertEqual(self.api.patch(
                route_path.replace(str(self.project.pk), str(self.other.pk)), updated,
                format="json",
            ).status_code, 404)
            change = self.api.patch(route_path, updated, format="json")
            self.assertEqual(change.status_code, 202, change.data)
            self.assertFalse(change.data["publication"]["acknowledged"])
            route.refresh_from_db()
            self.assertEqual(route.effective_event_pattern, "invoice.*")
            self.assertEqual(route.conditions, {})
            self.assertEqual(self.projection(1)[0]["event_pattern"], "invoice.*")
            self.assertEqual(self.api.patch(route_path, updated, format="json").status_code, 409)
            self.assertEqual(self.api.delete(
                route_path, {"expected_revision": rev}, format="json"
            ).status_code, 409)
            revision = change.data["publication"]["revision"]
            removed = self.api.delete(route_path, {"expected_revision": revision}, format="json")
            self.assertEqual(removed.status_code, 202, removed.data)
            self.assertTrue(removed.data["deleted"])
            self.assertFalse(removed.data["publication"]["acknowledged"])
            self.assertEqual(self.projection(0), [])
            self.assertFalse(EventRoute.objects.filter(pk=route.pk).exists())

        def acknowledged(*args, **kwargs):
            self.source.refresh_from_db()
            return {**pending(), "revision": self.source.updated_at.isoformat()}

        with (
            self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)),
            patch("apps.ingress.source_lifecycle.go_history._read_v3", side_effect=acknowledged),
        ):
            created = self.api.post(self.path, self.data, format="json")
            self.assertEqual(created.status_code, 201)
            self.assertTrue(created.data["publication"]["acknowledged"])
        self.assertFalse(Event.objects.exists())
        self.assertFalse(UsageMonthly.objects.exists())

    def test_plan_role_association_and_legacy_scope_are_enforced(self):
        with (
            self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)),
            patch("apps.ingress.source_lifecycle.go_history._read_v3", return_value={}),
        ):
            self.assertEqual(self.api.post(
                self.path, {**self.data, "endpoint": str(self.foreign.pk)}, format="json",
            ).status_code, 404)
            self.assertEqual(self.api.post(
                self.path, {**self.data, "extra": True}, format="json",
            ).status_code, 400)
            self.subscription.status = "canceled"
            self.subscription.save(update_fields=["status"])
            self.assertEqual(self.api.post(self.path, self.data, format="json").status_code, 403)
            self.member.role = "viewer"
            self.member.save(update_fields=["role"])
            self.assertEqual(self.api.post(
                self.path, {**self.data, "conditions": {}}, format="json"
            ).status_code, 403)
            self.member.role = "developer"
            self.member.save(update_fields=["role"])
            self.source.provider = "shopify"
            self.source.save(update_fields=["provider"])
            data = {**self.data, "event_pattern": "*", "conditions": {}}
            created = self.api.post(self.path, data, format="json")
            self.assertEqual(created.status_code, 201, created.data)
            route = self.path + f'{created.data["id"]}/'
            self.assertEqual(self.api.delete(
                route, {"expected_revision": created.data["publication"]["revision"]},
                format="json",
            ).status_code, 400)

    def test_existing_route_write_contract_advances_publication_revision(self):
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            path = f"/control/v2/projects/{self.project.pk}/incoming/routes/"
            before = self.source.updated_at
            response = self.api.post(path, self.data, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            self.source.refresh_from_db()
            self.assertGreater(self.source.updated_at, before)


    def test_invalid_conditions_do_not_expose_exception_details(self):
        with (
            self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)),
            patch("apps.ingress.route_lifecycle.validate_conditions", side_effect=ValueError(
                "fixture-internal-exception-detail",
            )),
        ):
            response = self.api.post(self.path, self.data, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("fixture-internal-exception-detail", str(response.data))
        self.assertFalse(EventRoute.objects.exists())

    def test_persisted_testing_denied_before_all_route_lifecycle_operations(self):
        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("Stored future Testing scope fixture requires rollback-only PostgreSQL.")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute(
                "ALTER TABLE webhooks_project DROP CONSTRAINT "
                "wh_project_environment_production_only"
            )
        testing = Project.objects.create(
            account=self.project.account, name="Testing route fixture",
            slug="testing-route-fixture",
            environment=Project.Environment.TESTING,
        )
        source = IncomingSource.objects.create(
            project=testing, provider="custom", name="Testing source", routing="rules",
            signing_secret="testing-only-route-fixture",
        )
        endpoint = Endpoint.objects.create(
            project=testing, name="Testing receiver", url="https://example.test/source",
        )
        route = EventRoute.objects.create(source=source, endpoint=endpoint, event_pattern="*")
        path = f"/control/v2/projects/{testing.pk}/incoming/route-lifecycle/"
        detail = path + f"{route.pk}/"
        revision = source.updated_at.isoformat()
        with (
            patch("apps.ingress.route_lifecycle._locked_source") as locked,
            patch("apps.ingress.route_lifecycle._snapshot") as snapshot,
        ):
            self.assertEqual(self.api.get(path).status_code, 404)
            self.assertEqual(self.api.post(path, {
                "source": str(source.pk), "endpoint": str(endpoint.pk),
                "event_pattern": "order.*", "conditions": {},
            }, format="json").status_code, 404)
            self.assertEqual(self.api.patch(detail, {
                "expected_revision": revision, "event_pattern": "order.*",
                "conditions": {}, "is_active": True,
            }, format="json").status_code, 404)
            self.assertEqual(self.api.delete(
                detail, {"expected_revision": revision}, format="json",
            ).status_code, 404)
            locked.assert_not_called()
            snapshot.assert_not_called()
        self.assertEqual(EventRoute.objects.get(pk=route.pk).event_pattern, "*")
