import json
from datetime import timedelta
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingMessage, IncomingSource
from apps.ingress.routing_preview import _GO_CLIENT
from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class RoutingPreviewTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Routing preview", slug="routing-preview")
        self.project = Project.objects.create(account=account, name="Dev", slug="preview")
        self.other = Project.objects.create(account=account, name="Other", slug="other")
        ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="team", status="active",
        )
        self.member = AccountMembership.objects.create(
            account=account, user=get_user_model().objects.create_user("preview-user"),
            role="developer",
        )
        _, token = ControlToken.issue(
            user=self.member.user, name="Preview fixture",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.source = IncomingSource.objects.create(
            project=self.project, provider="custom", name="Source", routing="rules",
            signing_secret="fixture-signing-secret",
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/webhook",
        )
        self.path = (
            f"/control/v2/projects/{self.project.pk}/incoming/sources/"
            f"{self.source.pk}/routing-preview/"
        )

    def test_saved_preview_uses_typed_semantics_no_side_effects_and_scope(self):
        EventRoute.objects.create(
            source=self.source, endpoint=self.endpoint, event_pattern="",
            condition_pattern="order.*", conditions={
                "mode": "all", "rules": [{"path": "paid", "op": "eq", "value": True}],
            },
        )
        data = {"event_type": "order.paid", "payload": {"paid": True}}
        response = self.api.post(self.path, data, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["destinations"], [
            {"id": str(self.endpoint.pk), "name": self.endpoint.name},
        ])
        self.assertEqual(response.data["basis"], "saved")
        self.assertTrue(response.data["preview_only"])
        self.assertEqual(self.api.post(
            self.path, {**data, "payload": {"paid": 1}}, format="json",
        ).data["destinations"], [])
        self.assertEqual(self.api.post(
            self.path.replace(str(self.project.pk), str(self.other.pk)), data, format="json",
        ).status_code, 404)
        self.assertEqual(self.api.post(
            self.path, {**data, "payload": []}, format="json",
        ).status_code, 400)
        self.member.role = "viewer"
        self.member.save(update_fields=["role"])
        self.assertEqual(self.api.post(self.path, data, format="json").status_code, 403)
        for model in (Event, IncomingMessage, UsageMonthly):
            self.assertFalse(model.objects.exists())

    def test_go_preview_requires_exact_response_scope(self):
        self.source.go_managed = True
        self.source.save(update_fields=["go_managed"])
        sample = {"event_type": "order.paid", "payload": {"amount": 9007199254740995}}

        def respond(method, url, **kwargs):
            self.assertEqual(method, "POST")
            self.assertEqual(
                url,
                f"http://go-private.test/internal/v2/inbound-sources/{self.source.pk}/routing-preview/",
            )
            self.assertEqual(kwargs["headers"]["X-Hookstride-Project"], str(self.project.pk))
            self.assertEqual(json.loads(kwargs["content"]), sample)
            return httpx.Client(transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={
                    "project": str(self.project.pk), "source": str(self.source.pk),
                    "basis": "published", "preview_only": True,
                    "destination_ids": [str(self.endpoint.pk)],
                }, headers={
                    "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-Routing-Preview-V2": "1",
                }),
            )).stream(method, url, **kwargs)

        with (
            self.settings(
                GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
                GO_DASHBOARD_ORIGIN="http://go-private.test",
            ),
            patch("apps.ingress.routing_preview.project_history_token", return_value="fixture"),
            patch.object(_GO_CLIENT, "stream", side_effect=respond),
        ):
            response = self.api.post(self.path, sample, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["basis"], "published")

    def test_go_preview_fails_closed_without_repeating_post(self):
        self.source.go_managed = True
        self.source.save(update_fields=["go_managed"])
        sample = {"event_type": "order.paid", "payload": {}}
        marker = {"X-Hookstride-Private-Routing-Preview-V2": "1"}
        ok = {"project": str(self.project.pk), "source": str(self.source.pk),
              "basis": "published", "preview_only": True,
              "destination_ids": [str(self.endpoint.pk)]}
        for status, headers, body, expected in (
            (200, {}, ok, 503),
            (404, {}, {}, 503),
            (404, marker, {}, 503),
            (401, marker, {}, 503),
            (400, marker, {}, 400),
            (400, {}, {}, 503),
            (201, marker, ok, 503),
            (200, marker, {**ok, "project": str(self.other.pk)}, 503),
            (200, marker, {**ok, "source": str(self.endpoint.pk)}, 503),
            (200, marker, {**ok, "preview_only": False}, 503),
        ):
            with self.subTest(status=status, headers=headers, body=body):
                def reply(_request, code=status, data=body, extra=headers):
                    return httpx.Response(
                        code, json=data, headers={"X-Hookstride-Data-Plane": "go", **extra},
                    )

                transport = httpx.MockTransport(reply)
                with (
                    httpx.Client(transport=transport) as backend,
                    self.settings(
                        GO_DASHBOARD_PROJECT_ID=str(self.project.pk),
                        GO_DASHBOARD_ORIGIN="http://go-private.test",
                    ),
                    patch(
                        "apps.ingress.routing_preview.project_history_token",
                        return_value="fixture",
                    ),
                    patch.object(_GO_CLIENT, "stream", wraps=backend.stream) as stream,
                ):
                    response = self.api.post(self.path, sample, format="json")
                self.assertEqual(response.status_code, expected, response.data)
                stream.assert_called_once()
                self.assertEqual(stream.call_args.args[0], "POST")
                self.assertIn("/internal/v2/", stream.call_args.args[1])

    def test_persisted_testing_project_is_denied_before_any_preview_runtime(self):
        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("Stored future Testing scope fixture requires rollback-only PostgreSQL.")
        # TestCase wraps this DDL in its own rollback. Do not weaken the actual
        # Production-only migration or use a mocked project environment.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute(
                "ALTER TABLE webhooks_project DROP CONSTRAINT "
                "wh_project_environment_production_only"
            )
        project = Project.objects.create(
            account=self.project.account, name="Testing fixture", slug="testing-preview",
            environment=Project.Environment.TESTING,
        )
        source = IncomingSource.objects.create(
            project=project, name="Testing fixture", provider="custom", routing="rules",
            signing_secret="fixture-testing-secret", go_managed=True,
        )
        path = f"/control/v2/projects/{project.pk}/incoming/sources/{source.pk}/routing-preview/"
        with (
            patch("apps.ingress.routing_preview._go_preview") as go_preview,
            patch("apps.ingress.routing_preview.resolve_destinations") as django_preview,
        ):
            response = self.api.post(
                path, {"event_type": "test.event", "payload": {}}, format="json",
            )
        self.assertEqual(response.status_code, 404)
        go_preview.assert_not_called()
        django_preview.assert_not_called()
