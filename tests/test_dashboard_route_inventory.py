import base64
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Project


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.b64encode(b"r" * 32).decode(),
)
class DashboardRouteInventoryTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Route QA", slug="route-qa")
        self.project = Project.objects.create(account=account, name="Dev", slug="route-dev")
        self.other = Project.objects.create(account=account, name="Other", slug="route-other")
        self.member = AccountMembership.objects.create(
            account=account,
            user=get_user_model().objects.create_user("route-lifecycle"),
            role="developer",
        )
        _, token = ControlToken.issue(
            user=self.member.user,
            name="Routing QA",
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.source = IncomingSource.objects.create(
            project=self.project,
            provider="custom",
            name="Source",
            routing="rules",
            signing_secret="fixture-scope-secret",
            go_managed=True,
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Receiver",
            url="https://example.test/receiver",
        )
        self.foreign = Endpoint.objects.create(
            project=self.other,
            name="Other",
            url="https://example.test/other",
        )
        self.subscription = ProjectSubscription.objects.create(
            project=self.project,
            provider="direct",
            plan_code="team",
            status="active",
        )
        self.path = f"/control/v2/projects/{self.project.pk}/incoming/route-lifecycle/"

    def test_dashboard_route_read_is_scoped_and_validates_writes(self):
        route = EventRoute.objects.create(source=self.source, endpoint=self.endpoint)
        result = self.api.get(self.path, {"limit": 1, "offset": 0})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data["project_id"], str(self.project.pk))
        self.assertEqual(result.data["count"], 1)
        self.assertEqual(result.data["routes"][0]["id"], str(route.pk))
        self.assertEqual(
            result.data["routes"][0]["source_revision"], self.source.updated_at.isoformat()
        )
        self.assertNotIn("fixture-scope-secret", result.content.decode())
        self.assertIn("POST", result["Allow"])
        self.assertEqual(self.api.post(self.path, {}, format="json").status_code, 400)
        other = self.path.replace(str(self.project.pk), str(self.other.pk))
        self.assertEqual(self.api.get(other, {"route_id": route.pk}).data["routes"], [])
        self.assertEqual(self.api.get(self.path + "?limit=1&limit=2").status_code, 400)
        self.member.delete()
        self.assertEqual(self.api.post(self.path, {}, format="json").status_code, 404)
        self.assertEqual(self.api.get(self.path).status_code, 404)
