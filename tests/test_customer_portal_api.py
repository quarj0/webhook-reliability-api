from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.customer_portal.models import PortalBinding, PortalConfig, PortalSession
from apps.webhooks.models import Account, Endpoint, Event, Project
from tests.enterprise_fixtures import enterprise_contract


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class PortalTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Merchant", slug="merchant")
        self.project = Project.objects.create(account=self.account, name="Portal", slug="portal")
        self.paid = ProjectSubscription.objects.create(
            project=self.project,
            provider=ProjectSubscription.Provider.DIRECT,
            plan_code="flex",
            status=ProjectSubscription.Status.ACTIVE,
            metadata={"flex_credits": 5000},
        )
        self.actor = get_user_model().objects.create_user(username="merchant")
        UserMFA.objects.create(user=self.actor, enrollment_deferred=True)
        self.member = AccountMembership.objects.create(
            user=self.actor, account=self.account, role=AccountMembership.Role.OWNER
        )
        self.token, raw = ControlToken.issue(
            user=self.actor,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=2),
            dashboard_without_mfa=True,
        )
        self.merchant = APIClient()
        self.merchant.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.base = f"/control/v2/projects/{self.project.pk}/"
        self.portal = "/control/v2/portal/"
        self.origin = "https://merchant.example.com"
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Receiver",
            url="https://receiver.example.com/secret?key=token",
        )
        self.old_event = Event.objects.create(
            endpoint=self.endpoint, event_type="old.event", payload={"secret": "old-secret"}
        )
        result = self.merchant.put(
            self.base + "portal/config/",
            {
                "brand_name": "Merchant",
                "accent_color": "#123456",
                "origins": [self.origin],
                "event_types": ["invoice.paid"],
            },
            format="json",
        )
        self.assertEqual(result.status_code, 200, result.data)
        result = self.merchant.post(
            self.base + "portal/bindings/",
            {
                "destination_id": str(self.endpoint.pk),
                "customer_reference": "customer-1",
                "receiver_origins": ["https://receiver.example.com"],
            },
            format="json",
        )
        self.assertEqual(result.status_code, 201, result.data)
        self.binding = result.data["id"]
        self.event = Event.objects.create(
            endpoint=self.endpoint, event_type="invoice.paid", payload={"secret": "dont-leak"}
        )
        self.customer, self.session = self.issue(
            ["events:read", "destinations:read", "subscriptions:write", "events:replay"]
        )

    def issue(self, scopes):
        result = self.merchant.post(
            self.base + "portal-sessions/",
            {"binding_id": self.binding, "origin": self.origin, "scopes": scopes},
            format="json",
        )
        self.assertEqual(result.status_code, 201, result.data)
        self.assertIn("no-store", result["Cache-Control"])
        row = PortalSession.objects.get(pk=result.data["id"])
        self.assertNotEqual(row.token_digest, result.data["token"])
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION="Bearer " + result.data["token"], HTTP_ORIGIN=self.origin
        )
        return client, result.data["id"]

    def test_history_cutoff_and_audience(self):
        response = self.customer.get(self.portal + "events/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r["id"] for r in response.data["results"]], [str(self.event.pk)])
        self.assertNotIn("dont-leak", str(response.data))
        self.assertEqual(
            self.customer.get(self.portal + f"events/{self.old_event.pk}/").status_code, 404
        )
        self.assertGreaterEqual(self.customer.get(self.base + "portal/config/").status_code, 400)
        self.assertGreaterEqual(self.merchant.get(self.portal + "events/").status_code, 400)

    def test_origin_and_revoke(self):
        original = self.customer._credentials.copy()
        self.customer.credentials(**{**original, "HTTP_ORIGIN": "https://other.example.com"})
        self.assertEqual(self.customer.get(self.portal + "events/").status_code, 401)
        self.customer.credentials(**original)
        self.assertEqual(
            self.merchant.delete(self.base + f"portal-sessions/{self.session}/").status_code, 204
        )
        self.assertEqual(self.customer.get(self.portal + "events/").status_code, 401)

    def test_role_and_expiry(self):
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        self.assertGreaterEqual(self.customer.get(self.portal + "events/").status_code, 400)
        self.member.role = AccountMembership.Role.OWNER
        self.member.save(update_fields=["role"])
        PortalSession.objects.filter(pk=self.session).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertGreaterEqual(self.customer.get(self.portal + "events/").status_code, 400)

    def test_binding_exclusive_and_revocation(self):
        self.assertEqual(
            self.merchant.delete(self.base + f"portal/bindings/{self.binding}/").status_code, 204
        )
        response = self.merchant.post(
            self.base + "portal/bindings/",
            {"destination_id": str(self.endpoint.pk), "customer_reference": "customer-2"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertGreaterEqual(self.customer.get(self.portal + "events/").status_code, 400)
        self.assertEqual(PortalBinding.objects.count(), 1)

    def test_scope_and_subscriptions(self):
        read_only, _ = self.issue(["events:read"])
        self.assertEqual(read_only.get(self.portal + "destination/").status_code, 403)
        self.assertEqual(
            read_only.put(
                self.portal + "subscriptions/", {"event_types": ["invoice.paid"]}, format="json"
            ).status_code,
            403,
        )
        response = self.customer.put(
            self.portal + "subscriptions/", {"event_types": ["invoice.paid"]}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        response = self.merchant.get(self.base + "portal/bindings/?event_type=invoice.paid")
        self.assertEqual(len(response.data["results"]), 1)
        response = self.customer.get(self.portal + "destination/")
        self.assertNotIn("secret", response.data["url"])
        self.assertNotIn("token", response.data["url"])
        self.assertEqual(
            self.customer.put(
                self.portal + "subscriptions/", {"event_types": ["unapproved"]}, format="json"
            ).status_code,
            400,
        )

    def test_cross_destination_go_filter_and_replay(self):
        other = Endpoint.objects.create(
            project=self.project, name="Other", url="https://other.example.com/"
        )
        other_event = Event.objects.create(endpoint=other, event_type="invoice.paid", payload={})
        valid = {
            "id": str(self.event.pk),
            "endpoint": str(self.endpoint.pk),
            "created_at": self.event.created_at.isoformat(),
            "event_type": "invoice.paid",
            "status": "delivered",
            "attempt_count": 1,
            "payload": {"secret": "hidden"},
        }
        foreign = {**valid, "id": str(other_event.pk), "endpoint": str(other.pk)}
        with (
            patch("apps.customer_portal.views.uses_go_history", return_value=True),
            patch("apps.customer_portal.views._read", return_value={"results": [foreign]}),
        ):
            self.assertEqual(self.customer.get(self.portal + "events/").status_code, 503)
        with (
            patch("apps.customer_portal.views.uses_go_history", return_value=True),
            patch("apps.customer_portal.views._read", return_value=foreign),
            patch("apps.customer_portal.views.replay") as writer,
        ):
            result = self.customer.post(
                self.portal + f"events/{other_event.pk}/replay/",
                {"request_id": str(uuid4())},
                format="json",
            )
            self.assertEqual(result.status_code, 404)
            writer.assert_not_called()
        with (
            patch("apps.customer_portal.views.uses_go_history", return_value=True),
            patch("apps.customer_portal.views._read", return_value=valid),
            patch(
                "apps.customer_portal.views.replay", return_value=(201, {"id": str(uuid4())})
            ) as writer,
        ):
            request_id = str(uuid4())
            path = self.portal + f"events/{self.event.pk}/replay/"
            self.assertEqual(
                self.customer.post(path, {"request_id": request_id}, format="json").status_code, 201
            )
            self.assertEqual(
                self.customer.post(path, {"request_id": request_id}, format="json").status_code, 201
            )
            self.assertEqual(writer.call_args_list[0].args[2], writer.call_args_list[1].args[2])

    def test_origin_removal_is_permanent(self):
        config = {
            "brand_name": "Merchant",
            "accent_color": "#123456",
            "origins": ["https://other.example.com"],
            "event_types": ["invoice.paid"],
        }
        self.assertEqual(
            self.merchant.put(self.base + "portal/config/", config, format="json").status_code, 200
        )
        config["origins"] = [self.origin]
        self.assertEqual(
            self.merchant.put(self.base + "portal/config/", config, format="json").status_code, 200
        )
        self.assertEqual(self.customer.get(self.portal + "events/").status_code, 401)

    def test_destination_url_updates_require_grant_and_approved_origin(self):
        client, _ = self.issue(["destinations:write"])
        route = self.portal + "destination/"
        self.assertEqual(
            self.customer.patch(
                route, {"url": "https://receiver.example.com/next"}, format="json"
            ).status_code,
            403,
        )
        self.assertEqual(
            client.patch(route, {"url": "https://foreign.example.com/"}, format="json").status_code,
            403,
        )
        self.assertEqual(
            client.patch(
                route, {"url": "https://receiver.example.com/?secret=1"}, format="json"
            ).status_code,
            400,
        )
        with (
            patch("apps.webhooks.serializers.validate_public_webhook_url"),
            patch("apps.customer_portal.views.require_reachable_destination"),
        ):
            result = client.patch(
                route, {"url": "https://receiver.example.com/next"}, format="json"
            )
            self.assertEqual(result.status_code, 200, result.data)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.url, "https://receiver.example.com/next")

    def test_portal_test_dispatch_namespaced_and_subscription_fenced(self):
        client, _ = self.issue(["test:send"])
        route = self.portal + "test/"
        request_id = str(uuid4())
        value = {"request_id": request_id, "event_type": "invoice.paid"}
        with patch("apps.customer_portal.views.dispatch_portal_test") as dispatch:
            self.assertEqual(client.post(route, value, format="json").status_code, 403)
            dispatch.assert_not_called()
        self.customer.put(
            self.portal + "subscriptions/", {"event_types": ["invoice.paid"]}, format="json"
        )
        with (
            patch("apps.customer_portal.views.uses_go_history", return_value=True),
            patch(
                "apps.customer_portal.views.dispatch_portal_test",
                return_value=(201, {"id": str(uuid4())}),
            ) as dispatch,
        ):
            self.assertEqual(client.post(route, value, format="json").status_code, 202)
            self.assertEqual(dispatch.call_args.args[1], self.endpoint)
            self.assertNotEqual(str(dispatch.call_args.args[2]["request_id"]), request_id)

    def test_merchant_foreign_scope_and_no_digest_in_inventory(self):
        foreign_account = Account.objects.create(name="Foreign", slug="foreign")
        foreign_project = Project.objects.create(
            account=foreign_account, name="Foreign", slug="foreign"
        )
        foreign_endpoint = Endpoint.objects.create(
            project=foreign_project, name="Foreign", url="https://foreign.example.com/"
        )
        response = self.merchant.post(
            self.base + "portal/bindings/",
            {"destination_id": str(foreign_endpoint.pk), "customer_reference": "foreign"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.merchant.get(
                f"/control/v2/projects/{foreign_project.pk}/portal-sessions/"
            ).status_code,
            404,
        )
        rows = self.merchant.get(self.base + "portal-sessions/").data["results"]
        self.assertEqual(rows[0]["id"], self.session)
        self.assertNotIn("token", rows[0])
        self.assertNotIn("token_digest", rows[0])

    def test_issuer_revocation_and_no_origin(self):
        original = self.customer._credentials.copy()
        self.customer.credentials(HTTP_AUTHORIZATION=original["HTTP_AUTHORIZATION"])
        self.assertEqual(self.customer.get(self.portal + "session/").status_code, 401)
        self.customer.credentials(**original)
        self.token.revoke()
        self.assertEqual(self.customer.get(self.portal + "session/").status_code, 401)

    def test_reject_invalid_origin_and_extra_fields(self):
        config = {"brand_name": "Merchant", "accent_color": "#123456", "event_types": []}
        for invalid in [
            "http://merchant.example.com",
            "https://*.example.com",
            "https://127.0.0.1",
            "https://user@merchant.example.com",
            "https://merchant.example.com/path",
            "https://merchant.example.com?",
        ]:
            with self.subTest(invalid=invalid):
                self.assertEqual(
                    self.merchant.put(
                        self.base + "portal/config/",
                        {**config, "origins": [invalid]},
                        format="json",
                    ).status_code,
                    400,
                )
        self.assertEqual(
            self.merchant.put(
                self.base + "portal/config/",
                {**config, "origins": [self.origin], "html": "<script>"},
                format="json",
            ).status_code,
            400,
        )

    def test_two_customers_in_same_project_are_independent(self):
        endpoint_b = Endpoint.objects.create(
            project=self.project, name="Receiver B", url="https://other.example.com/hook"
        )
        response = self.merchant.post(
            self.base + "portal/bindings/",
            {
                "destination_id": str(endpoint_b.pk),
                "customer_reference": "customer-2",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        binding_a = self.binding
        self.binding = response.data["id"]
        customer_b, _ = self.issue(["events:read", "destinations:read", "subscriptions:write"])
        self.binding = binding_a
        event_b = Event.objects.create(endpoint=endpoint_b, event_type="invoice.paid", payload={})
        self.assertEqual(
            self.customer.get(self.portal + "destination/").data["id"], str(self.endpoint.pk)
        )
        self.assertEqual(
            customer_b.get(self.portal + "destination/").data["id"], str(endpoint_b.pk)
        )
        self.assertEqual(
            [row["id"] for row in self.customer.get(self.portal + "events/").data["results"]],
            [str(self.event.pk)],
        )
        self.assertEqual(
            [row["id"] for row in customer_b.get(self.portal + "events/").data["results"]],
            [str(event_b.pk)],
        )
        self.assertEqual(self.customer.get(self.portal + f"events/{event_b.pk}/").status_code, 404)
        self.assertEqual(customer_b.get(self.portal + f"events/{self.event.pk}/").status_code, 404)
        self.assertEqual(
            customer_b.put(
                self.portal + "subscriptions/", {"event_types": ["invoice.paid"]}, format="json"
            ).status_code,
            200,
        )
        self.assertEqual(self.customer.get(self.portal + "destination/").data["event_types"], [])
        self.assertEqual(
            customer_b.get(self.portal + "destination/").data["event_types"], ["invoice.paid"]
        )

    def test_paid_branding_downgrade_and_repurchase_preserve_existing_state(self):
        path = self.base + "portal/config/"
        session_path = self.portal + "session/"
        original = self.customer.get(session_path)
        self.assertEqual(original.data["brand_name"], "Merchant")
        self.assertTrue(original.data["white_label_available"])
        self.paid.status = ProjectSubscription.Status.CANCELLED
        self.paid.save(update_fields=["status"])
        with self.settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False):
            for result in (self.merchant.get(path), self.customer.get(session_path)):
                self.assertEqual(result.status_code, 200, result.data)
                self.assertEqual(result.data["brand_name"], "Hookstride")
                self.assertEqual(result.data["accent_color"], "#4f46e5")
                self.assertFalse(result.data["white_label_available"])
            custom = {
                "brand_name": "No longer eligible",
                "accent_color": "#ffffff",
                "origins": [self.origin],
                "event_types": ["invoice.paid"],
            }
            denied = self.merchant.put(path, custom, format="json")
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.data["code"], "PLAN_FEATURE_REQUIRED")
            standard = self.merchant.put(
                path,
                {
                    **custom,
                    "brand_name": "Hookstride",
                    "accent_color": "#4f46e5",
                    "event_types": ["invoice.paid", "invoice.refunded"],
                },
                format="json",
            )
            self.assertEqual(standard.status_code, 200)
            self.assertFalse(standard.data["white_label_available"])
        config = PortalConfig.objects.get(project=self.project)
        self.assertEqual(config.brand_name, "Merchant")
        self.assertEqual(config.accent_color, "#123456")
        self.assertEqual(config.event_types, ["invoice.paid", "invoice.refunded"])
        # The same portal bearer retains ordinary scoped capabilities, not paid branding.
        self.assertEqual(self.customer.get(self.portal + "events/").status_code, 200)
        self.paid.status = ProjectSubscription.Status.ACTIVE
        self.paid.save(update_fields=["status"])
        self.assertTrue(self.customer.get(session_path).data["white_label_available"])
        self.assertEqual(self.customer.get(session_path).data["brand_name"], "Merchant")
        self.paid.refresh_from_db()
        self.assertEqual(self.paid.metadata, {"flex_credits": 5000})

    def test_branding_eligibility_uses_only_actual_current_workspace_terms(self):
        path = self.portal + "session/"
        self.paid.plan_code = "team"
        self.paid.current_period_end = timezone.now() + timedelta(days=1)
        self.paid.save(update_fields=["plan_code", "current_period_end"])
        self.assertTrue(self.customer.get(path).data["white_label_available"])
        self.paid.current_period_end = timezone.now() - timedelta(seconds=1)
        self.paid.save(update_fields=["current_period_end"])
        self.assertFalse(self.customer.get(path).data["white_label_available"])
        contract = enterprise_contract(self.account)
        self.assertTrue(self.customer.get(path).data["white_label_available"])
        contract.status = WorkspaceEnterpriseContract.Status.REVOKED
        contract.save(update_fields=["status"])
        self.assertFalse(self.customer.get(path).data["white_label_available"])
        enterprise_contract(self.account, expired=True)
        foreign = Account.objects.create(name="Other paid workspace", slug="other-paid")
        foreign_project = Project.objects.create(
            account=foreign, name="Foreign paid", slug="foreign-paid"
        )
        ProjectSubscription.objects.create(
            project=foreign_project,
            provider=ProjectSubscription.Provider.DIRECT,
            plan_code="team",
            current_period_end=timezone.now() + timedelta(days=1),
        )
        enterprise_contract(foreign)
        self.assertFalse(self.customer.get(path).data["white_label_available"])

    def test_free_can_configure_only_standard_branding_and_no_global_bypass(self):
        self.paid.status = ProjectSubscription.Status.CANCELLED
        self.paid.save(update_fields=["status"])
        project = Project.objects.create(
            account=self.account, name="Free fixture", slug="free-fixture"
        )
        path = f"/control/v2/projects/{project.pk}/portal/config/"
        payload = {
            "brand_name": "Merchant",
            "accent_color": "#123456",
            "origins": [self.origin],
            "event_types": ["invoice.paid"],
        }
        with self.settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False):
            self.assertEqual(self.merchant.put(path, payload, format="json").status_code, 403)
            self.assertFalse(PortalConfig.objects.filter(project=project).exists())
            payload.update(brand_name="Hookstride", accent_color="#4F46E5")
            result = self.merchant.put(path, payload, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertFalse(result.data["white_label_available"])
            self.assertEqual(result.data["accent_color"], "#4f46e5")
