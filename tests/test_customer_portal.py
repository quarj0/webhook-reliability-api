import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

import dns.name
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.destinations.models import PortalBrand, PortalSession
from apps.destinations.portal import ownership_record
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

    @patch("apps.destinations.portal.dns.resolver.Resolver")
    def test_exact_record_and_verification_lifecycle(self, resolver):
        host = "hooks.example.com"
        response = self.client.put(self.root, {**self.brand, "hostname": host}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        record = response.data["dns_records"][0]
        self.assertEqual(
            record,
            {
                "type": "TXT",
                "name": "_hookstride-portal.hooks.example.com",
                "value": response.data["proof"],
                "ttl": None,
            },
        )
        self.assertEqual(response.data["routing_status"], "merchant_proxy_required")
        self.assertIsNone(response.data["verification_expires_at"])
        name = dns.name.from_text(record["name"] + ".")
        other_name = dns.name.from_text("unrelated.example.com.")
        answer = resolver.return_value.resolve.return_value
        answer.canonical_name = other_name
        answer.rrset = SimpleNamespace(name=name)
        answer.__iter__.return_value = iter([SimpleNamespace(strings=[record["value"].encode()])])
        self.assertEqual(
            self.client.post(self.root, {"action": "verify"}, format="json").status_code, 400
        )
        answer.canonical_name = name
        answer.rrset = SimpleNamespace(name=other_name)
        self.assertEqual(
            self.client.post(self.root, {"action": "verify"}, format="json").status_code, 400
        )
        answer.rrset = SimpleNamespace(name=name)
        answer.__iter__.return_value = iter([SimpleNamespace(strings=[b"unrelated"])])
        self.assertEqual(
            self.client.post(self.root, {"action": "verify"}, format="json").status_code, 400
        )
        text = record["value"].encode()
        answer.__iter__.return_value = iter([SimpleNamespace(strings=[text[:15], text[15:]])])
        checked = self.client.post(self.root, {"action": "verify"}, format="json")
        self.assertEqual(checked.status_code, 200, checked.data)
        self.assertTrue(checked.data["verified"])
        resolver.return_value.resolve.assert_called_with(name, "TXT", lifetime=3, search=False)
        current = self.client.get(self.root).data["brand"]
        self.assertEqual(current["dns_records"], [record])
        self.assertEqual(
            current["verification_expires_at"], checked.data["verification_expires_at"]
        )
        PortalBrand.objects.update(verified_until=timezone.now() - timedelta(seconds=1))
        self.assertFalse(self.client.get(self.root).data["brand"]["verified"])
        updated = self.client.put(
            self.root, {**self.brand, "hostname": "new.example.com"}, format="json"
        )
        self.assertNotEqual(updated.data["proof"], record["value"])
        self.assertFalse(updated.data["verified"])

    @patch("apps.destinations.portal.verified")
    def test_domain_change_during_dns_lookup_cannot_mark_new_domain_verified(self, verify):
        self.client.put(self.root, {**self.brand, "hostname": "hooks.example.com"}, format="json")

        def replace(*_):
            PortalBrand.objects.update(
                hostname="other.example.com", challenge=uuid4(), verified_until=None
            )
            return True

        verify.side_effect = replace
        response = self.client.post(self.root, {"action": "verify"}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIsNone(PortalBrand.objects.get().verified_until)

    @patch("apps.destinations.portal.verified")
    def test_current_plan_and_role_revalidated_after_dns_lookup(self, verify):
        self.client.put(self.root, {**self.brand, "hostname": "hooks.example.com"}, format="json")

        def downgrade(*_):
            ProjectSubscription.objects.filter(project=self.project).update(plan_code="flex")
            return True

        verify.side_effect = downgrade
        result = self.client.post(self.root, {"action": "verify"}, format="json")
        self.assertEqual(result.status_code, 403, result.data)
        self.assertIsNone(PortalBrand.objects.get().verified_until)
        self.assertNotIn("dns_records", self.client.get(self.root).data["brand"])
        ProjectSubscription.objects.filter(project=self.project).update(plan_code="team")

        def remove_authority(*_):
            AccountMembership.objects.filter(pk=self.member.pk).update(role="viewer")
            return True

        verify.side_effect = remove_authority
        self.assertEqual(
            self.client.post(self.root, {"action": "verify"}, format="json").status_code, 403
        )
        self.assertIsNone(PortalBrand.objects.get().verified_until)

    @patch("apps.destinations.portal.verified")
    def test_revoked_session_cannot_mark_domain_verified_after_dns_lookup(self, verify):
        self.client.put(self.root, {**self.brand, "hostname": "hooks.example.com"}, format="json")

        def revoke(*_):
            ControlToken.objects.filter(pk=self.token.pk).update(revoked_at=timezone.now())
            return True

        verify.side_effect = revoke
        response = self.client.post(self.root, {"action": "verify"}, format="json")
        self.assertIn(response.status_code, (401, 403), response.data)
        self.assertIsNone(PortalBrand.objects.get().verified_until)

    def test_domain_connect_template_only_expands_current_ownership_record(self):
        template = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "docs/domain-connect/hookstride.com.portal-ownership.json"
            ).read_text()
        )
        self.assertEqual(template["syncPubKeyDomain"], "hookstride.com")
        self.assertFalse(template["syncBlock"])
        self.assertTrue(template["hostRequired"])
        (record,) = template["records"]
        challenge = uuid4()
        for host in ("hooks.example.com", "team.hooks.example.com"):
            brand = SimpleNamespace(hostname=host, challenge=challenge)
            manual = ownership_record(brand)
            self.assertEqual(manual["type"], record["type"])
            self.assertEqual(manual["name"], record["host"] + "." + host)
            self.assertEqual(manual["value"], record["data"].replace("%challenge%", str(challenge)))
            self.assertNotIn("pointsTo", record)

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


    def test_self_service_requires_explicit_capabilities_and_scoped_endpoint(self):
        token = self.link()
        request = {"action": "history", "destination": str(self.endpoint.pk), "page": 1}
        self.assertEqual(self.read(token, **request).status_code, 403)
        self.issue["capabilities"] = ["replay"]
        self.assertEqual(self.client.post(self.root, self.issue, format="json").status_code, 400)
        self.issue["capabilities"] = ["history", "replay", "manage_endpoints"]
        token = self.link()
        with patch("apps.destinations.portal_self_service._history") as history:
            result = self.read(token, **{**request, "destination": str(uuid4())})
            self.assertEqual(result.status_code, 404)
            history.assert_not_called()
        self.assertEqual(self.read(token).data["endpoints"][0]["id"], str(self.endpoint.pk))

    @patch("apps.destinations.portal_self_service.go_history.uses_go_history", return_value=True)
    @patch("apps.destinations.portal_self_service.go_history._read")
    def test_history_rejects_foreign_rows_and_never_returns_payload(self, read, _available):
        self.issue["capabilities"] = ["history"]
        token = self.link()
        event = {"id": str(uuid4()), "endpoint": str(self.endpoint.pk), "event_type": "order.paid",
                 "status": "failed", "payload": {"secret": "never-return"}, "attempt_count": 2}
        read.return_value = {"count": 1, "results": [event]}
        response = self.read(token, action="history", destination=str(self.endpoint.pk), page=1)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn(b"never-return", response.content)
        self.assertEqual(read.call_args.args[2]["endpoint"], str(self.endpoint.pk))
        read.return_value = {"count": 1, "results": [{**event, "endpoint": str(uuid4())}]}
        self.assertEqual(self.read(token, action="history", destination=str(self.endpoint.pk),
                                   page=1).status_code, 503)

    @patch("apps.destinations.portal_self_service.go_history.event_detail")
    def test_attempt_details_are_scoped_and_do_not_expose_headers(self, detail):
        self.issue["capabilities"] = ["history"]
        token = self.link()
        event = str(uuid4())
        detail.return_value = {"id": event, "endpoint": str(self.endpoint.pk), "transport": "http",
                               "attempts": [{"attempt_number": 1, "status_code": 503,
                                             "request_headers": {"secret": "hidden"}}]}
        body = {"action": "history_detail", "destination": str(self.endpoint.pk), "event": event}
        result = self.read(token, **body)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertNotIn(b"hidden", result.content)
        detail.return_value["endpoint"] = str(uuid4())
        self.assertEqual(self.read(token, **body).status_code, 404)

    @patch("apps.destinations.portal_self_service.go_dashboard_replay.replay")
    @patch("apps.destinations.portal_self_service.go_history.event_detail")
    def test_replay_is_endpoint_bound_and_reuses_request_identity(self, detail, replay):
        self.issue["capabilities"] = ["history", "replay"]
        token = self.link()
        event = uuid4()
        detail.return_value = {"endpoint": str(uuid4()), "transport": "http"}
        body = {"action": "replay", "destination": str(self.endpoint.pk), "event": str(event)}
        self.assertEqual(self.read(token, **body).status_code, 404)
        replay.assert_not_called()
        detail.return_value = {"endpoint": str(self.endpoint.pk), "transport": "http"}
        replay.return_value = (201, {"id": str(uuid4()), "source_id": str(event)})
        for _ in range(2):
            self.assertEqual(self.read(token, **body).status_code, 201)
        self.assertEqual(replay.call_args_list[0], replay.call_args_list[1])

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    @patch("apps.destinations.portal_self_service.require_reachable_destination")
    @patch("apps.destinations.portal_self_service._validate_runtime")
    @patch("apps.destinations.portal_self_service.require_ingress_slot")
    def test_create_managed_endpoint_is_bound_to_approved_routes_and_idempotent(
        self, _slot, _runtime, _reachable, _url,
    ):
        from apps.destinations.models import PortalManagedEndpoint

        source = IncomingSource.objects.create(
            project=self.project, name="Orders", provider="custom",
            signing_secret="fixture", go_managed=True,
        )
        route = EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="paid",
        )
        self.issue.update(
            capabilities=["history", "replay", "manage_endpoints"], routes=[str(route.pk)],
        )
        token = self.link()
        body = {"action": "endpoint_create", "request_id": str(uuid4()), "name": "Child",
                "url": "https://child.example.org/hook", "routes": [str(route.pk)]}
        self.assertEqual(self.read(token, **{**body, "routes": [str(uuid4())]}).status_code, 404)
        created = self.read(token, **body)
        self.assertEqual(created.status_code, 201, created.data)
        self.assertTrue(created.data["signing_secret"])
        child = PortalManagedEndpoint.objects.get(owner=self.endpoint).destination
        self.assertEqual(child.project_id, self.project.pk)
        self.assertEqual(EventRoute.objects.filter(endpoint=child, source=source,
                                                    event_pattern="paid").count(), 1)
        repeated = self.read(token, **body)
        self.assertEqual(repeated.data["destination"], str(child.pk))
        self.assertNotIn("signing_secret", repeated.data)
        self.assertEqual(PortalManagedEndpoint.objects.count(), 1)
        child_route = EventRoute.objects.get(endpoint=child, source=source)
        toggled = self.read(token, action="endpoint_toggle", destination=str(child.pk),
                            route=str(child_route.pk), enabled=False)
        self.assertEqual(toggled.status_code, 200, toggled.data)
        child_route.refresh_from_db()
        self.assertFalse(child_route.is_active)
        Endpoint.objects.filter(pk=child.pk).update(url="https://other.example.org/hook")
        self.assertEqual(self.read(token, action="endpoint_rotate", destination=str(child.pk),
                                   revision=child.updated_at.isoformat()).status_code, 404)

    @patch("apps.webhooks.serializers.validate_public_webhook_url")
    @patch("apps.destinations.portal_self_service.require_reachable_destination")
    def test_endpoint_change_rotates_and_rejects_stale_revision(self, _reachable, _url):
        self.issue["capabilities"] = ["manage_endpoints"]
        token = self.link()
        revision = self.endpoint.updated_at.isoformat()
        body = {"action": "endpoint_update", "destination": str(self.endpoint.pk),
                "revision": revision, "name": "New", "url": "https://new.example.org/hook"}
        result = self.read(token, **body)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertTrue(result.data["signing_secret"])
        self.assertEqual(self.read(token, **body).status_code, 409)
        self.assertEqual(self.read(token).status_code, 200)


@skipUnless(connection.vendor == "postgresql", "requires real PostgreSQL")
class PortalDomainConcurrencyTests(TransactionTestCase):
    def test_committed_membership_revocation_during_dns_lookup_prevents_verification(self):
        cache.clear()
        user = get_user_model().objects.create_user(username="portal-race-owner")
        UserMFA.objects.create(user=user, confirmed_at=timezone.now())
        account = Account.objects.create(name="Portal race", slug="portal-race")
        member = AccountMembership.objects.create(user=user, account=account, role="owner")
        project = Project.objects.create(account=account, name="Race", slug="race")
        grant_test_team(account, project)
        _, raw = ControlToken.issue(
            user=user,
            name="Dashboard session",
            mfa_verified=True,
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        url = f"/control/v2/projects/{project.pk}/portal-sessions/"
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        brand = client.put(
            url,
            {
                "name": "Race",
                "logo": "",
                "accent": "#ab12ef",
                "hostname": "hooks.example.com",
            },
            format="json",
        )
        self.assertEqual(brand.status_code, 200, brand.data)
        started, released = ThreadEvent(), ThreadEvent()

        def suspended_dns(*_):
            started.set()
            if not released.wait(10):
                raise AssertionError("Fixture DNS observation timed out")
            return True

        def verify_request():
            close_old_connections()
            try:
                worker = APIClient()
                worker.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
                return worker.post(url, {"action": "verify"}, format="json").status_code
            finally:
                close_old_connections()

        with (
            patch("apps.destinations.portal.verified", side_effect=suspended_dns),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            future = pool.submit(verify_request)
            try:
                self.assertTrue(started.wait(10))
                AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            finally:
                released.set()
            self.assertEqual(future.result(timeout=10), 403)
        self.assertIsNone(PortalBrand.objects.get(workspace=account).verified_until)
