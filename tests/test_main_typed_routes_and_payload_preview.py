import hashlib
import hmac
import json
import time
from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Project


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
