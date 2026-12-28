from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.destinations.models import PortalSession
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Project
from tests.project_fixtures import grant_test_team


@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
class PortalTests(TestCase):
    def setUp(self):
        cache.clear()
        user = get_user_model().objects.create_user(username="merchant")
        UserMFA.objects.create(user=user, confirmed_at=timezone.now())
        account = Account.objects.create(name="Store", slug="store")
        self.member = AccountMembership.objects.create(user=user, account=account, role="owner")
        self.project = Project.objects.create(
            account=account, name="Store", slug="store", django_admission_epoch=uuid4()
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Shop", url="https://receiver.example.org/private"
        )
        self.token, raw = ControlToken.issue(
            user=user,
            name="Dashboard session",
            mfa_verified=True,
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.root = f"/control/v2/projects/{self.project.pk}/portal-sessions/"
        self.brand = {"name": "Store", "logo": "", "accent": "#ab12ef", "hostname": ""}
        self.issue = {"action": "issue", "destination": str(self.endpoint.pk)}

        grant_test_team(self.project.account, self.project)

    def link(self):
        result = self.client.post(self.root, self.issue, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        return result.data["token"]

    def read(self, token, **data):
        return APIClient().post(
            "/control/v2/customer-portal/",
            {"action": "read", **data},
            format="json",
            HTTP_X_PORTAL_SESSION=token,
        )

    def test_live_plan(self):
        self.assertEqual(self.client.put(self.root, self.brand, format="json").status_code, 200)
        token = self.link()
        self.assertEqual(self.read(token).data["brand"]["name"], "Store")
        ProjectSubscription.objects.filter(project=self.project).delete()
        self.assertEqual(self.read(token).status_code, 403)
        self.assertEqual(self.client.get(self.root).status_code, 403)
        self.assertEqual(self.client.put(self.root, self.brand, format="json").status_code, 403)
        self.assertEqual(self.client.post(self.root, self.issue, format="json").status_code, 403)

    def test_flex_can_issue_and_read(self):
        ProjectSubscription.objects.filter(project=self.project).update(plan_code="flex")
        self.assertEqual(self.read(self.link()).status_code, 200)

    def test_scope(self):
        old = self.link()
        current = self.link()
        self.assertEqual(self.read(old).status_code, 404)
        self.assertNotIn(b"private", self.read(current).content)
        self.assertEqual(
            self.read(current, action="toggle", id=str(uuid4()), enabled=True).status_code, 404
        )
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.read(current).status_code, 404)
        self.assertEqual(self.client.get(self.root).status_code, 403)

    def test_revocation(self):
        token = self.link()
        self.client.post(self.root, {**self.issue, "action": "revoke"}, format="json")
        self.assertEqual(self.read(token).status_code, 404)
        token = self.link()
        PortalSession.objects.update(expires_at=timezone.now())
        self.assertEqual(self.read(token).status_code, 404)

    def test_route(self):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Orders",
            provider="custom",
            signing_secret="fixture",
            go_managed=True,
        )
        route = EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="paid"
        )
        self.issue["routes"] = [str(route.pk)]
        token = self.link()
        response = self.read(token, action="toggle", id=str(route.pk), enabled=False)
        self.assertEqual(response.status_code, 200, response.data)
        route.refresh_from_db()
        self.assertFalse(route.is_active)
        self.assertEqual(self.read(token).status_code, 200)
        EventRoute.objects.filter(pk=route.pk).update(event_pattern="another")
        self.assertEqual(self.read(token).status_code, 404)

    @patch("apps.destinations.portal.studio._command")
    def test_one_test(self, command):
        command.side_effect = [(200, {"generation": 2}), (201, {"id": str(uuid4())})]
        token = self.link()
        for _ in range(2):
            self.assertEqual(self.read(token, action="test").status_code, 200)
        self.assertEqual(command.call_count, 2)

    @patch("apps.destinations.portal.verified")
    def test_domain_requires_current_plan_and_dns_proof(self, proof):
        body = {**self.brand, "hostname": "hooks.example.com"}
        response = self.client.put(self.root, body, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data["verified"])
        proof.return_value = False
        self.assertEqual(
            self.client.post(self.root, {"action": "verify"}, format="json").status_code, 400
        )
        proof.return_value = True
        self.assertTrue(
            self.client.post(self.root, {"action": "verify"}, format="json").data["verified"]
        )
        self.assertTrue(self.client.get(self.root).data["brand"]["verified"])
        ProjectSubscription.objects.filter(project=self.project).update(plan_code="flex")
        self.assertEqual(self.client.get(self.root).data["brand"]["hostname"], "")
        self.assertEqual(self.client.put(self.root, body, format="json").status_code, 403)
        self.assertEqual(self.client.put(self.root, self.brand, format="json").status_code, 200)

    def test_reject_foreign_destination_and_invalidate_after_receiver_change(self):
        other = Project.objects.create(account=self.project.account, name="Other", slug="other")
        receiver = Endpoint.objects.create(
            project=other, name="Other", url="https://example.org/other"
        )
        response = self.client.post(
            self.root, {**self.issue, "destination": str(receiver.pk)}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        token = self.link()
        Endpoint.objects.filter(pk=self.endpoint.pk).update(url="https://example.org/changed")
        self.assertEqual(self.read(token).status_code, 404)

    def test_enterprise(self):
        from apps.billing.models import WorkspaceEnterpriseContract

        now = timezone.now()
        WorkspaceEnterpriseContract.objects.create(
            workspace=self.project.account,
            reference="contract-test",
            valid_from=now - timedelta(days=1),
            valid_until=now + timedelta(days=1),
        )
        self.assertEqual(self.client.get(self.root).data["plan"], "custom")
        self.assertEqual(self.client.put(self.root, self.brand, format="json").status_code, 200)

    def test_flex_domain_requires_current_invoice(self):
        from django.core.management import call_command

        from apps.billing.models import PortalDomainTerm

        ProjectSubscription.objects.filter(project=self.project).update(plan_code="flex")
        payload = {**self.brand, "hostname": "hooks.example.com"}
        workspace = str(self.project.account_id)
        args = ("record_portal_domain_invoice", workspace, "paid-portal-fixture")
        self.assertFalse(self.client.get(self.root).data["domain_access"])
        call_command(*args, paid_at=timezone.now().isoformat())
        self.assertTrue(self.client.get(self.root).data["domain_access"])
        self.assertEqual(self.client.put(self.root, payload, format="json").status_code, 200)
        call_command(*args, revoke=True)
        self.assertFalse(self.client.get(self.root).data["domain_access"])
        self.assertEqual(self.client.put(self.root, payload, format="json").status_code, 403)
        PortalDomainTerm.objects.update(revoked_at=None, valid_until=timezone.now())
        self.assertFalse(self.client.get(self.root).data["domain_access"])
