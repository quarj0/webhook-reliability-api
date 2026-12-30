import hashlib
import hmac
import json
import time
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.verification import event_pattern_matches
from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class ProductionTypedRoutingTests(TestCase):
    def setUp(self):
        self.workspace = Account.objects.create(name="Fixtures", slug="typed-main")
        self.project = Project.objects.create(account=self.workspace, name="Project", slug="main")
        self.other = Project.objects.create(
            account=Account.objects.create(name="Outside", slug="typed-outside"),
            name="Outside",
            slug="outside",
        )
        self.user = get_user_model().objects.create_user("typed-developer")
        AccountMembership.objects.create(account=self.workspace, user=self.user, role="developer")
        _, token = ControlToken.issue(
            user=self.user, name="Fixture", expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.control = APIClient()
        self.control.credentials(HTTP_AUTHORIZATION="Bearer " + token)
        self.source = IncomingSource.objects.create(
            project=self.project, name="Source", provider="custom", routing="rules",
            signing_secret="fixture-inbound-secret",
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.test/webhook",
        )

    def control_url(self, suffix, project=None):
        return f"/control/v1/projects/{(project or self.project).pk}/{suffix}/"

    def typed_body(self):
        return {
            "source": str(self.source.pk), "endpoint": str(self.endpoint.pk),
            "event_pattern": "order.*",
            "conditions": {
                "mode": "all", "rules": [{"path": "data.paid", "op": "eq", "value": True}],
            },
        }

    def signed_ingress(self, event_id, paid, event_type="order.created"):
        payload = {"type": event_type, "id": event_id, "data": {"paid": paid}}
        body = json.dumps(payload, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(
            self.source.get_signing_secret().encode(), timestamp.encode() + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        return APIClient().post(
            f"/ingest/v1/{self.source.pk}/", body, content_type="application/json",
            HTTP_X_WEBHOOK_TIMESTAMP=timestamp, HTTP_X_WEBHOOK_SIGNATURE="sha256=" + signature,
        )

    def test_update_typed_conditions_preserves_legacy_fence_and_scope(self):
        plan = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        created = self.control.post(
            self.control_url("incoming/condition-routes"), self.typed_body(), format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        route = EventRoute.objects.get(pk=created.data["id"])
        original_signature = route.condition_signature
        suffix = f"incoming/routes/{route.pk}/conditions"
        new_conditions = self.typed_body()["conditions"]
        new_conditions["rules"][0]["value"] = False
        update = {"conditions": new_conditions}

        self.assertEqual(self.control.patch(
            self.control_url(suffix, self.other), update, format="json",
        ).status_code, 404)
        self.assertEqual(self.control.patch(
            self.control_url(suffix), update, format="json",
        ).status_code, 200)
        route.refresh_from_db()
        self.assertEqual(route.conditions, new_conditions)
        self.assertEqual(route.condition_pattern, "order.*")
        self.assertEqual(route.event_pattern, "")
        self.assertNotEqual(route.condition_signature, original_signature)

        plan.status = "canceled"
        plan.save(update_fields=["status"])
        self.assertEqual(self.control.patch(
            self.control_url(suffix), update, format="json",
        ).status_code, 403)
        route.refresh_from_db()
        self.assertEqual(route.conditions, new_conditions)
        self.assertEqual(route.event_pattern, "")

    def test_validator_exception_never_discloses_internal_details(self):
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        typed = self.control_url("incoming/condition-routes")
        legacy = self.control_url("incoming/routes")
        created = self.control.post(typed, self.typed_body(), format="json")
        self.assertEqual(created.status_code, 201, created.data)
        route = EventRoute.objects.get(pk=created.data["id"])
        original_conditions = route.conditions
        suffix = f"incoming/routes/{route.pk}/conditions"
        with patch("apps.ingress.control_api.validate_conditions",
                   side_effect=ValueError("INTERNAL fixture secret")):
            for url in (typed, legacy):
                response = self.control.post(url, self.typed_body(), format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("conditions", response.data)
                self.assertNotIn("INTERNAL", str(response.data))
            response = self.control.patch(self.control_url(suffix),
                                          {"conditions": {}}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
            self.assertIn("conditions", response.data)
            self.assertNotIn("INTERNAL", str(response.data))
        route.refresh_from_db()
        self.assertEqual(route.conditions, original_conditions)
        self.assertEqual(EventRoute.objects.count(), 1)

    @patch("apps.ingress.views.deliver_event.delay")
    def test_paid_typed_route_fails_closed_for_legacy_workers_and_wrong_json_type(self, delay):
        typed = self.control_url("incoming/condition-routes")
        legacy = self.control_url("incoming/routes")
        sources = self.control_url("incoming/sources")
        body = self.typed_body()
        self.assertFalse(self.control.get(sources).data["sources"][0]["advanced_conditions"])
        self.assertEqual(self.control.post(typed, body, format="json").status_code, 403)
        plan = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        self.assertTrue(self.control.get(sources).data["sources"][0]["advanced_conditions"])
        # The dashboard-compatible alias must store the same fail-closed representation.
        aliased = self.control.post(legacy, body, format="json")
        self.assertEqual(aliased.status_code, 201, aliased.data)
        alias_route = EventRoute.objects.get(pk=aliased.data["id"])
        self.assertEqual(alias_route.event_pattern, "")
        self.assertEqual(alias_route.condition_pattern, "order.*")
        self.assertEqual(alias_route.conditions, body["conditions"])
        alias_route.delete()
        self.assertEqual(self.control.post(
            self.control_url("incoming/condition-routes", self.other), body, format="json",
        ).status_code, 404)
        created = self.control.post(typed, body, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        route = EventRoute.objects.get(pk=created.data["id"])
        self.assertEqual(created.data["conditions"], body["conditions"])
        self.assertEqual(self.control.get(legacy).data["routes"][0]["event_pattern"], "order.*")
        self.assertEqual(route.event_pattern, "")
        self.assertFalse(event_pattern_matches(route.event_pattern, "order.created"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            EventRoute.objects.filter(pk=route.pk).update(event_pattern="*")
        self.assertEqual(self.signed_ingress("matching", True).data["routed"], 1)
        self.assertEqual(self.signed_ingress("wrong-type", 1).data["routed"], 0)
        wrong_pattern = self.signed_ingress("wrong-pattern", True, "inventory.added")
        self.assertEqual(wrong_pattern.data["routed"], 0)
        plan.status = ProjectSubscription.Status.INACTIVE
        plan.save(update_fields=["status"])
        self.assertEqual(self.signed_ingress("downgraded", True).data["routed"], 0)
        self.assertEqual(Event.objects.count(), 1)

    def test_old_app_insert_uses_safe_database_defaults(self):
        route_id = uuid4()
        ids = [
            model._meta.get_field("id").get_db_prep_value(value, connection)
            for model, value in (
                (EventRoute, route_id),
                (IncomingSource, self.source.pk),
                (Endpoint, self.endpoint.pk),
            )
        ]
        with connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO ingress_eventroute
                   (id, source_id, endpoint_id, event_pattern, match_path, match_value,
                    is_active, created_at)
                   VALUES (%s, %s, %s, 'ordinary', '', '', true, %s)""",
                [*ids, timezone.now()],
            )
        route = EventRoute.objects.get(pk=route_id)
        self.assertEqual(route.event_pattern, "ordinary")
        self.assertEqual((route.conditions, route.condition_pattern, route.condition_signature),
                         ({}, "", ""))

    def test_preview_uses_existing_formats_without_creating_or_charging_delivery(self):
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        url = reverse("control-delivery-payload-preview", args=[self.project.pk])
        self.assertEqual(self.control.get(url).data, {"available": True})
        self.assertEqual(self.control.get(
            reverse("control-delivery-payload-preview", args=[self.other.pk]),
        ).status_code, 404)
        fixture = {
            "event_type": "order.created", "payload": {"status": "paid"},
            "field_map": {},
        }
        raw = self.control.post(url, {**fixture, "payload_format": "raw"}, format="json")
        self.assertEqual(raw.status_code, 200, raw.data)
        self.assertEqual(json.loads(raw.data["body"]), fixture["payload"])
        mapped = self.control.post(url, {
            **fixture, "payload_format": "mapped", "field_map": {"state": "payload.status"},
        }, format="json")
        self.assertEqual(mapped.status_code, 200, mapped.data)
        self.assertEqual(json.loads(mapped.data["body"]), {"state": "paid"})
        self.assertEqual(mapped.data["bytes"], len(mapped.data["body"].encode()))
        self.assertEqual(mapped.data["sample_event_id"], "00000000-0000-4000-8000-000000000001")
        self.assertEqual(
            self.control.post(url, {
                **fixture, "payload_format": "raw", "payload": "x" * 25_000,
            }, format="json").status_code, 413,
        )
        self.assertFalse(Event.objects.exists())
        self.assertFalse(UsageMonthly.objects.exists())
