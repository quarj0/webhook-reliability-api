"""Next dashboard control-resource integration and project-isolation contracts."""

import base64
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    ControlToken,
    ProjectSubscription,
    UserMFA,
    WorkspaceInvitation,
)
from apps.ingress.models import EventRoute, IncomingSource, ReferenceBinding
from apps.webhooks.models import Account, Endpoint, Project
from config.billing_catalog import catalog_defaults
from tests.project_fixtures import grant_test_team


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"k" * 32).decode(),
    HOOKSTRIDE_FRONTEND_ORIGIN="https://stage.example.com",
    PAYSTACK_SECRET_KEY="test-only",
)
class DashboardResourceContractTests(TestCase):
    def test_unavailable_versioned_plan_keeps_unknown_commercial_features(self):
        from apps.controlplane.serializers import ControlProjectSerializer

        unavailable = {
            "plan": None, "included": None, "available": False,
            "retention_days": None, "code": "WORKSPACE_PLAN_UNAVAILABLE",
        }
        with patch(
            "apps.billing.workspace_entitlements.workspace_plan_features",
            return_value=unavailable,
        ):
            serializer = ControlProjectSerializer()
            self.assertEqual(
                serializer.get_workspace_plan_features(self.production), unavailable,
            )
            self.assertIsNone(unavailable["included"])

    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="control-owner@example.com",
            email="control-owner@example.com",
        )
        self.viewer = user_model.objects.create_user(
            username="control-viewer@example.com",
            email="control-viewer@example.com",
        )
        self.account = Account.objects.create(name="Demo", slug="dashboard-demo")
        self.other = Account.objects.create(name="Separate", slug="dashboard-separate")
        self.production = Project.objects.create(
            account=self.account,
            slug="production",
            name="Production",
        )
        self.staging = Project.objects.create(
            account=self.account,
            slug="staging",
            name="Staging",
        )
        self.foreign = Project.objects.create(
            account=self.other,
            slug="production",
            name="Other Production",
        )
        for project in (self.production, self.staging, self.foreign):
            ProjectSubscription.objects.create(
                project=project,
                provider="direct",
                plan_code="free",
                status="active",
            )
        AccountMembership.objects.create(
            account=self.account, user=self.owner, role="owner"
        )
        AccountMembership.objects.create(
            account=self.account, user=self.viewer, role="viewer"
        )
        UserMFA.objects.create(
            user=self.owner,
            encrypted_secret="test-only",
            confirmed_at=timezone.now(),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.production,
            name="Destination",
            url="https://example.com/webhook",
        )
        self.staging_endpoint = Endpoint.objects.create(
            project=self.staging,
            name="Stage Destination",
            url="https://example.com/stage",
        )
        self.client = APIClient()
        self.as_user(self.owner)

    @override_settings(WEBHOOK_ADVANCED_ROUTE_CONDITIONS_ENABLED=False)
    def test_advanced_rule_conditions_are_typed_and_fail_closed(self):
        from apps.ingress.models import EventRoute
        from apps.ingress.verification import matches_route

        grant_test_team(self.account, self.production)
        source = IncomingSource.objects.create(
            project=self.production, name="Advanced", provider="custom",
            routing="rules", signing_secret="test-only",
        )
        rules = [{"path": "order.paid", "op": "eq", "value": True},
                 {"path": "order.id", "op": "exists"}]
        data = {"source": str(source.pk), "endpoint": str(self.endpoint.pk),
                "event_pattern": "*", "conditions": {"mode": "all", "rules": rules}}
        result = self.client.post(self.url("incoming/routes/"), data, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        route = EventRoute.objects.get(pk=result.data["id"])
        self.assertEqual(route.event_pattern, "")
        self.assertEqual(route.condition_pattern, "*")
        self.assertTrue(route.condition_signature)
        self.assertTrue(matches_route(route, {"order": {"paid": True, "id": None}}, "order.paid"))
        self.assertFalse(matches_route(route, {"order": {"paid": 1, "id": "a"}}, "order.paid"))
        self.assertFalse(matches_route(route, {"order": {"paid": True}}, "order.paid"))
        self.assertTrue(matches_route(
            route, {"order": {"paid": True, "id": "a"}}, "order.paid",
        ))
        route.is_active = False
        route.save(update_fields=["is_active"])
        data["conditions"] = {"mode": "all", "rules": [{"path": "constructor", "op": "exists"}]}
        self.assertEqual(self.client.post(
            self.url("incoming/routes/"), data, format="json",
        ).status_code, 400)

    def test_advanced_routes_block_go_transition_and_schema_rollback(self):
        import importlib
        import json

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from django.apps import apps
        from django.core.exceptions import ValidationError
        from django.db import connection

        from apps.controlplane.go_inbound_sync import seal_managed_sources
        from apps.ingress.models import EventRoute

        grant_test_team(self.account, self.production)
        source = IncomingSource.objects.create(
            project=self.production, name="Conditional", provider="custom",
            routing="rules", signing_secret="test-secret-long-enough",
        )
        rule = EventRoute.objects.create(
            source=source, endpoint=self.endpoint, event_pattern="", condition_pattern="*",
            conditions={
                "mode": "all", "rules": [{"path": "order.paid", "op": "eq", "value": True}],
            },
        )
        source.go_managed = True
        with self.assertRaises(ValidationError):
            source.save(update_fields=["go_managed"])
        source.refresh_from_db()
        self.assertFalse(source.go_managed)

        migration = importlib.import_module("apps.ingress.migrations.0008_route_conditions")
        bridge = importlib.import_module(
            "apps.ingress.migrations.0009_dev_typed_route_legacy_fence"
        )
        from django.db import migrations

        conversion = next(
            operation for operation in bridge.Migration.operations
            if isinstance(operation, migrations.RunPython)
        )
        self.assertFalse(conversion.reversible)
        with self.assertRaises(RuntimeError):
            migration.guard_reverse(apps, type("Editor", (), {"connection": connection})())
        # A bulk write bypasses model guards; Go projection must still exclude the rule.
        IncomingSource.objects.filter(pk=source.pk).update(go_managed=True)
        key = b"k" * 32
        configs = dict(seal_managed_sources(self.production.pk, key))
        sealed = configs[source.pk]
        aad = f"hookstride:go-inbound:v1:{self.production.pk}:{source.pk}".encode("ascii")
        config = json.loads(AESGCM(key).decrypt(sealed[:12], sealed[12:], aad))
        self.assertEqual(config["routes"], [])
        rule.delete()
        migration.guard_reverse(apps, type("Editor", (), {"connection": connection})())

    @override_settings(HOOKSTRIDE_TEAM_ACTIVE_DESTINATION_LIMIT=7)
    def test_billing_catalog_reports_only_configured_resource_limits(self):
        from apps.billing.control_api import _resource_limits_catalog

        catalog = _resource_limits_catalog()
        self.assertEqual(catalog["free"]["active_projects"], 1)
        from importlib.util import find_spec
        expected = 7 if find_spec("apps.billing.destination_capacity") else None
        self.assertEqual(catalog["team"]["active_destinations"], expected)
        response = self.client.get(self.url("billing/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["resource_limits"], catalog)
        self.assertIs(response.data["plan_quote_verification"], True)

    @override_settings(CONTROL_DEFAULT_EVENT_QUOTA=50_000)
    def test_standard_free_offer_is_independent_of_current_workspace_plan(self):
        billing_url = f"/control/v2/projects/{self.production.pk}/billing/"
        public = self.client.get("/control/v2/billing/catalog/")
        self.assertEqual(public.status_code, 200, public.content)
        offer = public.json()["free"]["monthly_event_quota"]
        self.assertEqual(offer, 50_000)
        subscription = self.production.subscription
        for plan, quota in (("free", 1_234), ("flex", 1_234), ("team", 250_000)):
            with self.subTest(plan=plan):
                self.production.monthly_event_quota = quota
                self.production.save(update_fields=["monthly_event_quota"])
                subscription.plan_code = plan
                subscription.metadata = {"flex_credits": 120} if plan == "flex" else {}
                subscription.save(update_fields=["plan_code", "metadata"])
                response = self.client.get(billing_url)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["commercial_plan"], plan)
                self.assertEqual(response.data["free_monthly_event_quota"], offer)
                self.assertNotEqual(response.data["free_monthly_event_quota"], quota)
        # The old dashboard must not invent a standard offer when configuration
        # is absent, even though current paid access is still known.
        with override_settings(CONTROL_DEFAULT_EVENT_QUOTA=None):
            response = self.client.get(billing_url)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertIsNone(response.data["free_monthly_event_quota"])

    @override_settings(
        HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=True,
        HOOKSTRIDE_TEAM_ACTIVE_DESTINATION_LIMIT=7,
        WEBHOOK_EGRESS_PROXY="http://proxy.example.test:3128",
        HOOKSTRIDE_SLACK_ALERT_PLANS=("free", "flex", "team"),
        HOOKSTRIDE_WEBHOOK_ALERT_PLANS=("free", "flex", "team"),
    )
    def test_commercial_entitlements_follow_the_active_workspace_across_projects(self):
        from apps.alerts.channels import available_channels
        from apps.ingress.verification import matches_route

        source = IncomingSource.objects.create(
            project=self.staging, name="Conditional", provider="custom",
            routing="rules", signing_secret="test-only",
        )
        subscription = self.production.subscription
        billing_url = self.url("billing/", self.staging.pk)
        team_url = f"/control/v1/workspaces/{self.account.pk}/team/"
        destination_url = self.url(
            f"destinations/{self.staging_endpoint.pk}/delivery/", self.staging.pk,
        )
        analytics_url = self.url("delivery-metrics/?days=30", self.staging.pk)
        limits = {"free": (1, 3), "flex": (3, 10), "team": (10, 7)}
        channel_access = {"free": [], "flex": ["slack"], "team": ["slack", "webhook"]}
        for plan in ("free", "flex", "team"):
            with self.subTest(plan=plan):
                subscription.plan_code = plan
                subscription.metadata = {"flex_credits": 10} if plan == "flex" else {}
                subscription.save(update_fields=["plan_code", "metadata"])
                paid = plan != "free"
                extended = plan == "team"
                billing = self.client.get(billing_url)
                self.assertEqual(billing.status_code, 200)
                self.assertEqual(billing.data["plan_limits"][plan], {
                    "retention_days": {"free": 7, "flex": 30, "team": 90}[plan],
                    "polling_groups": {"free": 1, "flex": 3, "team": 10}[plan],
                })
                actual = billing.data["workspace_plan_features"]
                self.assertEqual(actual["plan"], plan)
                self.assertEqual(actual["included"], {
                    "advanced_routing": paid,
                    "payload_transformations": paid,
                    "slack_alerts": paid,
                    "paid_notification_credits": paid,
                    "custom_webhook_alerts": extended,
                    "bulk_replay": paid,
                    "advanced_recovery": extended,
                    "advanced_analytics": extended,
                })
                self.assertIs(actual["available"]["advanced_routing"], paid)
                self.assertIs(actual["available"]["payload_transformations"], paid)
                self.assertIs(actual["available"]["paid_notification_credits"], False)
                self.assertIs(actual["available"]["bulk_replay"], paid)
                self.assertIs(actual["available"]["advanced_recovery"], False)
                catalog = billing.data["resource_limits"][plan]
                self.assertEqual(
                    (catalog["active_projects"], catalog["active_destinations"]), limits[plan],
                )
                self.assertIs(self.client.get(team_url).data["can_invite"], paid)
                self.assertEqual(available_channels(self.staging), channel_access[plan])
                self.assertEqual(
                    self.client.get(analytics_url).status_code, 200 if extended else 403,
                )
                sources = self.client.get(self.url("incoming/sources/", self.staging.pk))
                self.assertIs(sources.data["sources"][0]["advanced_conditions"], paid)
                mapped = self.client.post(destination_url, {
                    "payload_format": "mapped", "field_map": {"example": "payload.example"},
                }, format="json")
                self.assertEqual(mapped.status_code, 200 if paid else 403, mapped.data)

        route = EventRoute.objects.create(
            source=source, endpoint=self.staging_endpoint, event_pattern="", condition_pattern="*",
            conditions={
                "mode": "all", "rules": [{"path": "id", "op": "exists"}],
            },
        )
        self.assertTrue(matches_route(route, {"id": "test"}, "order.created"))
        subscription.current_period_end = timezone.now() - timedelta(seconds=1)
        subscription.save(update_fields=["current_period_end"])
        downgraded = self.client.get(billing_url).data["workspace_plan_features"]
        self.assertEqual(downgraded["plan"], "free")
        self.assertFalse(matches_route(route, {"id": "test"}, "order.created"))
        reset = self.client.post(destination_url, {
            "payload_format": "envelope", "field_map": {},
        }, format="json")
        self.assertEqual(reset.status_code, 200, reset.data)

    def test_stale_plan_quote_is_rejected_before_checkout(self):
        from apps.billing.views import _plan_catalog
        plan = _plan_catalog()["team"]
        response = self.client.post(self.url("billing/checkout/"), {
            "plan_code": "team", "expected_plan_amount_minor": plan["amount_minor"] + 1,
            "expected_plan_currency": plan["currency"],
        }, format="json")
        self.assertEqual(response.status_code, 409)

    @patch("apps.billing.control_api._paystack")
    @patch("apps.billing.views._paystack")
    def test_flex_bundle_checkout_charges_once_and_grants_reserved_credits(self, verify, provider):
        from apps.billing.views import _plan_catalog, _reconcile_verified_payment

        plan = _plan_catalog()["flex"]
        bundle_amount = plan["amount_minor"]
        bundle_credits = plan["credits_per_purchase"]
        overview = self.client.get(self.url("billing/"))
        self.assertEqual(overview.data["flex_max_bundles_per_checkout"], 20)
        provider.return_value = {"authorization_url": "https://checkout.paystack.com/example-session"}
        response = self.client.post(
            self.url("billing/flex-checkout/"),
            {
                "plan_code": "flex", "flex_bundles": 10,
                "expected_plan_amount_minor": 10 * bundle_amount,
                "expected_plan_currency": plan["currency"],
                "expected_flex_credits": 10 * bundle_credits,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        record = BillingRecord.objects.get(subscription=self.production.subscription)
        provider.assert_called_once()
        self.assertEqual(provider.call_args.args, ("/transaction/initialize",))
        self.assertEqual(provider.call_args.kwargs["payload"]["amount"], str(10 * bundle_amount))
        self.assertEqual(record.amount_minor, 10 * bundle_amount)
        self.assertEqual(record.reserved_plan["credits_per_purchase"], 10 * bundle_credits)
        self.assertEqual(record.status, "unverified")
        payment = {
            "status": "success", "reference": record.external_id, "currency": record.currency,
        }
        verify.return_value = {**payment, "amount": bundle_amount}
        self.assertEqual(_reconcile_verified_payment(record.external_id), "mismatch")
        record.refresh_from_db()
        self.assertIsNone(record.credits_granted)
        verify.return_value = {**payment, "amount": record.amount_minor}
        # Settlement must use the stored grant, not the current public offer.
        changed = {
            **plan, "amount_minor": bundle_amount + 100, "credits_per_purchase": bundle_credits + 1,
        }
        with patch("apps.billing.views._plan_catalog", return_value={"flex": changed}):
            self.assertEqual(_reconcile_verified_payment(record.external_id), "succeeded")
            self.assertEqual(_reconcile_verified_payment(record.external_id), "already")
        record.refresh_from_db()
        subscription = self.production.subscription
        subscription.refresh_from_db()
        self.assertEqual(record.credits_granted, 10 * bundle_credits)
        self.assertEqual(subscription.metadata["flex_credits"], 10 * bundle_credits)

    @patch("apps.billing.control_api._paystack")
    def test_revised_sandbox_quotes_and_reserves_ghs_300_for_250k_flex(self, provider):
        from config.billing_catalog import catalog_defaults

        with (
            patch.dict("os.environ", {"BILLING_PLANS_JSON": ""}),
            override_settings(
                HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG=True,
                HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1],
                PAYSTACK_SECRET_KEY="sk_test_fixture",
            ),
        ):
            provider.return_value = {
                "authorization_url": "https://checkout.paystack.com/example-session",
            }
            request = {
                "plan_code": "flex", "flex_bundles": 10,
                "expected_plan_amount_minor": 30_000, "expected_plan_currency": "GHS",
            }
            legacy = self.client.post(self.url("billing/flex-checkout/"), {
                **request, "expected_flex_credits": 100_000,
            }, format="json")
            self.assertEqual(legacy.status_code, 409, legacy.data)
            provider.assert_not_called()
            revised = self.client.post(self.url("billing/flex-checkout/"), {
                **request, "expected_flex_credits": 250_000,
            }, format="json")
            self.assertEqual(revised.status_code, 201, revised.data)
            provider.assert_called_once()
            self.assertEqual(provider.call_args.kwargs["payload"]["amount"], "30000")
            self.assertEqual(provider.call_args.kwargs["payload"]["currency"], "GHS")
            record = BillingRecord.objects.get(subscription=self.production.subscription)
            self.assertEqual(record.reserved_plan["credits_per_purchase"], 250_000)

    @patch("apps.billing.control_api._paystack")
    def test_flex_bundle_checkout_rejects_bad_or_incomplete_quotes_without_charging(self, provider):
        from apps.billing.views import _plan_catalog

        plan = _plan_catalog()["flex"]
        quote = {
            "plan_code": "flex", "flex_bundles": 10,
            "expected_plan_amount_minor": 10 * plan["amount_minor"],
            "expected_plan_currency": plan["currency"],
            "expected_flex_credits": 10 * plan["credits_per_purchase"],
        }
        for payload, status_code in (
            ({**quote, "flex_bundles": 0}, 400),
            ({**quote, "flex_bundles": 21}, 400),
            ({**quote, "flex_bundles": 1.5}, 400),
            ({**quote, "plan_code": "team"}, 400),
            ({key: value for key, value in quote.items() if key != "expected_flex_credits"}, 400),
            ({**quote, "expected_plan_amount_minor": plan["amount_minor"]}, 409),
            ({**quote, "expected_flex_credits": plan["credits_per_purchase"]}, 409),
            ({**quote, "expected_plan_currency": "USD"}, 409),
        ):
            with self.subTest(payload=payload):
                response = self.client.post(
                    self.url("billing/flex-checkout/"), payload, format="json",
                )
                self.assertEqual(response.status_code, status_code, response.data)
                self.assertFalse(BillingRecord.objects.exists())
        self.assertEqual(
            self.client.post(self.url("billing/checkout/"), quote, format="json").status_code, 400,
        )
        self.assertFalse(BillingRecord.objects.exists())
        provider.assert_not_called()

    def as_user(self, user):
        _, token = ControlToken.issue(
            user=user,
            name="Integration test",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=user == self.owner,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def url(self, suffix, project=None):
        return f"/control/v1/projects/{project or self.production.pk}/{suffix}"

    @override_settings(HOOKSTRIDE_FREE_ACTIVE_SOURCE_LIMIT=1,
                       HOOKSTRIDE_FREE_ACTIVE_ROUTE_LIMIT=1)
    def test_source_and_route_capacity_are_independent_and_project_scoped(self):
        sources = self.url("incoming/sources/")
        routes = self.url("incoming/routes/")
        payload = {"name": "Custom", "provider": "custom", "routing": "rules"}
        first = self.client.post(sources, payload, format="json")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(self.client.get(sources).data["capacity"], {
            "active": 1, "limit": None, "unlimited": True,
        })
        self.assertTrue(self.client.get(sources).data["connection_count_policy"]["unlimited"])
        self.assertEqual(self.client.post(sources, payload, format="json").status_code, 201)
        stripe = self.client.post(
            sources, {**payload, "name": "Stripe", "provider": "stripe"}, format="json",
        )
        self.assertEqual(stripe.status_code, 201, stripe.data)
        secret_url = self.url(f"incoming/sources/{stripe.data['id']}/secret/")
        self.assertEqual(self.client.post(
            secret_url, {"signing_secret": "whsec_test"}, format="json",
        ).status_code, 200)
        self.assertTrue(IncomingSource.objects.get(pk=stripe.data["id"]).is_active)
        route = {
            "source": first.data["id"], "endpoint": str(self.endpoint.pk), "event_pattern": "*",
        }
        self.assertEqual(self.client.post(routes, route, format="json").status_code, 201)
        self.assertEqual(self.client.get(routes).data["capacity"], {"active": 1, "limit": 1})
        self.assertEqual(self.client.post(
            routes, {**route, "event_pattern": "order.created"}, format="json",
        ).status_code, 403)
        self.assertEqual(self.client.post(
            self.url("incoming/sources/", self.staging.pk), payload, format="json",
        ).status_code, 201)

    @override_settings(HOOKSTRIDE_FREE_ACTIVE_SOURCE_LIMIT=2,
                       HOOKSTRIDE_FREE_ACTIVE_ROUTE_LIMIT=0)
    def test_source_default_forwarding_independent_of_custom_route_limit(self):
        for index in range(105):
            result = self.client.post(self.url("incoming/sources/"), {
                "name": f"Connection {index}", "provider": "custom", "routing": "rules",
                "default_destination": str(self.endpoint.pk),
            }, format="json")
            self.assertEqual(result.status_code, 201, result.data)
            self.assertTrue(result.data["default_route"]["is_source_default"])
        self.assertEqual(IncomingSource.objects.filter(project=self.production).count(), 105)
        self.assertEqual(EventRoute.objects.filter(
            source__project=self.production, is_source_default=True,
            endpoint=self.endpoint, is_active=True
        ).count(), 105)
        self.assertEqual(self.client.get(self.url("incoming/routes/")).data["capacity"],
                         {"active": 0, "limit": 0})
        route = {"source": result.data["id"], "endpoint": str(self.endpoint.pk)}
        self.assertEqual(self.client.post(self.url("incoming/routes/"), {
            **route, "event_pattern": "order.created",
        }, format="json").status_code, 403)
        self.assertEqual(self.client.post(self.url("incoming/routes/"), {
            **route, "event_pattern": "*", "source_default": True,
        }, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.url("incoming/routes/"), {
            **route, "event_pattern": "order.created", "source_default": True,
        }, format="json").status_code, 400)

    def test_legal_large_source_inventory_paginates_and_keeps_exact_scope(self):
        sources = [
            IncomingSource(project=self.production, name=f"Source {index:04}", provider="custom",
                           routing="rules", signing_secret="synthetic-metadata-only")
            for index in range(1025)
        ]
        IncomingSource.objects.bulk_create(sources)
        routes = [
            EventRoute(source=source, endpoint=self.endpoint, event_pattern="*",
                       is_source_default=True)
            for source in sources
        ]
        EventRoute.objects.bulk_create(routes)
        foreign = IncomingSource.objects.create(
            project=self.staging, name="Other", provider="custom", routing="rules",
            signing_secret="synthetic-foreign",
        )
        source_url = self.url("incoming/sources/")
        route_url = self.url("incoming/routes/")
        lifecycle_url = f"/control/v2/projects/{self.production.pk}/incoming/route-lifecycle/"
        for path in (source_url, route_url, lifecycle_url):
            self.assertEqual(self.client.get(path).status_code, 400)
            page = self.client.get(path + "?limit=100&offset=1000")
            self.assertEqual(page.status_code, 200, page.data)
            self.assertEqual(page.data["count"], 1025)
            key = "sources" if path == source_url else "routes"
            self.assertEqual(len(page.data[key]), 25)
            exact = self.client.get(path + f"?source_id={sources[-1].pk}&limit=1")
            self.assertEqual(exact.status_code, 200, exact.data)
            self.assertEqual(exact.data["count"], 1)
            self.assertEqual(len(exact.data[key]), 1)
            denied = self.client.get(path + f"?source_id={foreign.pk}&limit=1")
            self.assertEqual(denied.data["count"], 0)
        page = self.client.get(source_url + "?limit=100&offset=1000")
        self.assertEqual(page.data["provider_counts"]["custom"], 1025)
        self.assertTrue(page.data["sources"][0]["has_source_default"])
        volume = self.client.get(source_url + "?limit=100&offset=1000&sort=volume")
        self.assertEqual(volume.status_code, 200, volume.data)
        self.assertEqual(volume.data["sort_applied"], "name")
        exact = self.client.get(lifecycle_url + f"?route_id={routes[-1].pk}&limit=1")
        self.assertEqual(exact.data["routes"][0]["id"], str(routes[-1].pk))

    def test_source_creation_rechecks_expiry_after_workspace_lock(self):
        from apps.ingress.control_api import _lock_source_admission_project

        def lock_and_expire(project):
            result = _lock_source_admission_project(project)
            ControlToken.objects.filter(user=self.owner).update(
                expires_at=timezone.now() - timedelta(seconds=1),
            )
            return result

        with patch(
            "apps.ingress.control_api._lock_source_admission_project", side_effect=lock_and_expire,
        ):
            response = self.client.post(self.url("incoming/sources/"), {
                "name": "Expired", "provider": "custom", "routing": "rules",
                "default_destination": str(self.endpoint.pk),
            }, format="json")
        self.assertEqual(response.status_code, 401)
        self.assertFalse(IncomingSource.objects.filter(project=self.production).exists())
        self.assertFalse(EventRoute.objects.filter(source__project=self.production).exists())

    def test_workspace_team_permissions_and_invitation_lifecycle(self):
        grant_test_team(self.account, self.production)
        team_url = f"/control/v1/workspaces/{self.account.pk}/team/"
        response = self.client.get(team_url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data["members"]), 2)
        owner = next(row for row in response.data["members"] if row["role"] == "owner")
        self.assertTrue(owner["totp_enabled"])
        self.assertNotIn("encrypted_secret", owner)
        self.assertNotIn("recovery_digests", owner)
        with patch("apps.security.passwordless._mail") as mail:
            created = self.client.post(
                team_url,
                {"email": "new@example.com", "role": "developer"},
                format="json",
            )
        self.assertEqual(created.status_code, 201, created.data)
        mail.assert_called_once()
        invite = WorkspaceInvitation.objects.get(pk=created.data["id"])
        self.assertEqual(invite.account_id, self.account.pk)
        revoked = self.client.post(
            f"/control/v1/workspaces/{self.account.pk}/invitations/{invite.pk}/revoke/",
            {},
            format="json",
        )
        self.assertEqual(revoked.status_code, 200, revoked.data)
        invite.refresh_from_db()
        self.assertIsNotNone(invite.revoked_at)
        self.as_user(self.viewer)
        self.assertEqual(self.client.get(team_url).status_code, 403)
        self.assertEqual(
            self.client.post(
                team_url,
                {"email": "blocked@example.com", "role": "developer"},
                format="json",
            ).status_code,
            403,
        )
        self.as_user(self.owner)
        self.assertEqual(
            self.client.get(
                f"/control/v1/workspaces/{self.other.pk}/team/"
            ).status_code,
            404,
        )

    def test_team_owner_protected_and_member_change_is_audited(self):
        self.assertEqual(
            self.client.post(
                f"/control/v1/workspaces/{self.account.pk}/members/"
                f"{AccountMembership.objects.get(user=self.owner).pk}/",
                {"action": "remove"},
                format="json",
            ).status_code,
            403,
        )
        viewer_membership = AccountMembership.objects.get(user=self.viewer)
        response = self.client.post(
            f"/control/v1/workspaces/{self.account.pk}/members/{viewer_membership.pk}/",
            {"action": "role", "role": "developer"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        viewer_membership.refresh_from_db()
        self.assertEqual(viewer_membership.role, "developer")
        removed = self.client.post(
            f"/control/v1/workspaces/{self.account.pk}/members/{viewer_membership.pk}/",
            {"action": "remove"},
            format="json",
        )
        self.assertEqual(removed.status_code, 200, removed.data)
        viewer_membership.refresh_from_db()
        self.assertFalse(viewer_membership.is_active)

    @override_settings(HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1])
    @patch("apps.billing.control_api._paystack")
    def test_billing_checkout_is_project_scoped(self, provider):
        provider.return_value = {
            "authorization_url": "https://checkout.paystack.com/example-session",
        }
        overview = self.client.get(self.url("billing/"))
        self.assertEqual(overview.status_code, 200, overview.data)
        self.assertEqual(overview.data["records"], [])
        checkout = self.client.post(
            self.url("billing/checkout/"),
            {"plan_code": "team"},
            format="json",
        )
        self.assertEqual(checkout.status_code, 201, checkout.data)
        self.assertIn("paystack.com", checkout.data["authorization_url"])
        self.assertEqual(BillingRecord.objects.count(), 1)
        record = BillingRecord.objects.get()
        self.assertEqual(record.subscription.project, self.production)
        arguments = provider.call_args.kwargs["payload"]
        self.assertIn(str(self.production.pk), arguments["callback_url"])
        self.assertEqual(arguments["amount"], "19900")
        self.assertEqual(
            self.client.get(self.url("billing/", project=self.foreign.pk)).status_code,
            404,
        )
        self.as_user(self.viewer)
        self.assertEqual(self.client.get(self.url("billing/")).status_code, 404)
        self.assertEqual(
            self.client.post(
                self.url("billing/checkout/"),
                {"plan_code": "team"},
                format="json",
            ).status_code,
            404,
        )

    @override_settings(HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1])
    @patch("apps.billing.control_api._paystack")
    def test_plan_checkout_validates_displayed_quote_before_reserving_payment(self, provider):
        overview = self.client.get(self.url("billing/"))
        self.assertEqual(overview.status_code, 200, overview.data)
        self.assertIs(overview.data["plan_quote_verification"], True)
        for quote in (
            {"expected_plan_amount_minor": 9900, "expected_plan_currency": "GHS"},
            {"expected_plan_amount_minor": 19900, "expected_plan_currency": "USD"},
            {"expected_plan_amount_minor": 19900},
            {"expected_plan_currency": "GHS"},
        ):
            with self.subTest(quote=quote):
                response = self.client.post(
                    self.url("billing/checkout/"), {"plan_code": "team", **quote},
                    format="json",
                )
                self.assertEqual(response.status_code, 409, response.data)
                self.assertFalse(BillingRecord.objects.exists())
                provider.assert_not_called()
        provider.return_value = {
            "authorization_url": "https://checkout.paystack.com/example-session",
        }
        response = self.client.post(
            self.url("billing/checkout/"),
            {
                "plan_code": "team",
                "expected_plan_amount_minor": 19900,
                "expected_plan_currency": "GHS",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        provider.assert_called_once()
        self.assertEqual(provider.call_args.kwargs["payload"]["amount"], "19900")
        self.assertEqual(BillingRecord.objects.count(), 1)

    @patch("apps.billing.control_api._reconcile_verified_payment")
    def test_staging_and_production_payment_references_never_overlap(self, reconcile):
        reconcile.return_value = "succeeded"
        reference = "whr_" + "a" * 32
        BillingRecord.objects.create(
            subscription=self.staging.subscription,
            provider="direct",
            external_id=reference,
            plan_code="team",
            amount_minor=9900,
            currency="GHS",
            status="pending",
            occurred_at=timezone.now(),
        )
        forbidden = self.client.post(
            self.url("billing/verify/"),
            {"reference": reference},
            format="json",
        )
        self.assertEqual(forbidden.status_code, 404, forbidden.data)
        reconcile.assert_not_called()
        verified = self.client.post(
            self.url("billing/verify/", project=self.staging.pk),
            {"reference": reference},
            format="json",
        )
        self.assertEqual(verified.status_code, 200, verified.data)
        reconcile.assert_called_once_with(reference)

    def test_new_rules_source_creates_project_scoped_default_route(self):
        source = self.client.post(
            self.url("incoming/sources/"),
            {
                "name": "Simple provider",
                "provider": "custom",
                "routing": "rules",
                "default_destination": str(self.endpoint.pk),
            },
            format="json",
        )
        self.assertEqual(source.status_code, 201, source.data)
        route = EventRoute.objects.get(source_id=source.data["id"])
        self.assertEqual(route.endpoint_id, self.endpoint.pk)
        self.assertEqual(route.event_pattern, "*")
        self.assertEqual(source.data["default_route"]["id"], str(route.pk))

        before = IncomingSource.objects.count()
        foreign = self.client.post(
            self.url("incoming/sources/"),
            {
                "name": "Cross-project source",
                "provider": "custom",
                "routing": "rules",
                "default_destination": str(self.staging_endpoint.pk),
            },
            format="json",
        )
        self.assertEqual(foreign.status_code, 404)
        self.assertEqual(IncomingSource.objects.count(), before)

        invalid = self.client.post(
            self.url("incoming/sources/"),
            {
                "name": "Incorrect routing",
                "provider": "custom",
                "routing": "reference",
                "default_destination": str(self.endpoint.pk),
            },
            format="json",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(IncomingSource.objects.count(), before)

    def test_rule_source_without_default_forwards_only_matching_events(self):
        from apps.ingress.routing import resolve_destinations

        response = self.client.post(
            self.url("incoming/sources/"),
            {"name": "Filtered events", "provider": "custom", "routing": "rules"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertNotIn("default_route", response.data)
        source = IncomingSource.objects.get(pk=response.data["id"])
        self.assertFalse(EventRoute.objects.filter(source=source).exists())

        route = self.client.post(
            self.url("incoming/routes/"),
            {
                "source": str(source.pk),
                "endpoint": str(self.endpoint.pk),
                "event_pattern": "invoice.paid",
            },
            format="json",
        )
        self.assertEqual(route.status_code, 201, route.data)
        self.assertEqual(
            resolve_destinations(source, "invoice.paid", {}, ""), {self.endpoint.pk}
        )
        self.assertEqual(
            resolve_destinations(source, "invoice.failed", {}, ""), set()
        )

    @override_settings(HOOKSTRIDE_FREE_REFERENCE_BINDING_LIMIT=1,
                       HOOKSTRIDE_FREE_REGISTRATION_KEY_LIMIT=1)
    def test_reference_caps_preserve_retries_and_expired_or_revoked_slots(self):
        from apps.ingress.models import ReferenceRegistrationKey
        source = IncomingSource.objects.create(
            project=self.production, name="Ref", provider="custom",
            routing="reference", reference_path="data.reference", signing_secret="fixture-secret",
        )
        bindings = self.url("incoming/bindings/")
        keys = self.url("incoming/registration-keys/")
        binding = {
            "source": str(source.pk), "endpoint": str(self.endpoint.pk), "reference": "order-1",
        }
        self.assertEqual(self.client.post(bindings, binding, format="json").status_code, 201)
        self.assertEqual(self.client.post(bindings, binding, format="json").status_code, 200)
        denied = self.client.post(bindings, {**binding, "reference": "order-2"}, format="json")
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.get(bindings).data["capacity"], {"active": 1, "limit": 1})
        payload = {
            "source": str(source.pk), "endpoint": str(self.endpoint.pk),
            "name": "app", "expires_days": 7,
        }
        first = self.client.post(keys, payload, format="json")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(self.client.post(keys, payload, format="json").status_code, 403)
        self.assertEqual(self.client.get(keys).data["capacity"], {"active": 1, "limit": 1})
        ReferenceRegistrationKey.objects.filter(pk=first.data["id"]).update(
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        second = self.client.post(keys, payload, format="json")
        self.assertEqual(second.status_code, 201, second.data)
        revoke = self.client.post(
            self.url(f"incoming/registration-keys/{second.data['id']}/revoke/"), {}, format="json",
        )
        self.assertEqual(revoke.status_code, 200)
        self.assertEqual(self.client.get(keys).data["capacity"], {"active": 0, "limit": 1})
        self.assertEqual(
            self.client.get(self.url("incoming/bindings/", self.staging.pk)).data["capacity"],
            {"active": 0, "limit": 1},
        )

    @override_settings(HOOKSTRIDE_FREE_REGISTRATION_KEY_LIMIT=1)
    def test_reference_rotation_retires_old_key_without_using_another_slot(self):
        from apps.ingress.models import ReferenceRegistrationKey

        source = IncomingSource.objects.create(
            project=self.production, name="Ref", provider="custom", routing="reference",
            signing_secret="fixture-only",
        )
        keys = f"/control/v2/projects/{self.production.pk}/incoming/registration-keys/"
        created = self.client.post(
            keys, {"source": str(source.pk), "endpoint": str(self.endpoint.pk), "name": "App"},
            format="json",
        )
        assert created.status_code == 201
        rotate = f"{keys}{created.data['id']}/rotate/"
        first = self.client.post(rotate, {"expires_days": 14}, format="json")
        assert first.status_code == 201
        assert first["Cache-Control"] == "private, no-store"
        assert first.data["key"] != created.data["key"]
        assert self.client.post(rotate, {}, format="json").status_code == 409
        old = ReferenceRegistrationKey.objects.get(pk=created.data["id"])
        new = ReferenceRegistrationKey.objects.get(pk=first.data["id"])
        assert old.is_active is False
        assert new.is_active
        assert (new.source_id, new.endpoint_id) == (old.source_id, old.endpoint_id)
        assert self.client.get(keys).data["capacity"] == {"active": 1, "limit": 1}
        assert first.data["key"] not in str(self.client.get(keys).data)

    def test_v2_reference_delete_waits_for_go_fence_and_checks_project_scope(self):
        source = IncomingSource.objects.create(
            project=self.production, name="Ref", provider="custom", routing="reference",
            signing_secret="fixture-only", go_managed=True,
        )
        binding = ReferenceBinding.objects.create(
            source=source, endpoint=self.endpoint, reference="retire-once",
        )
        base = "/control/v2/projects/"
        local = f"{base}{self.production.pk}/incoming/bindings/{binding.pk}/"
        foreign = f"{base}{self.foreign.pk}/incoming/bindings/{binding.pk}/"
        with patch("apps.ingress.control_api.retire_reference_binding",
                   side_effect=[False, True]) as retire:
            assert self.client.delete(foreign).status_code == 404
            retire.assert_not_called()
            assert self.client.delete(local).status_code == 503
            assert ReferenceBinding.objects.filter(pk=binding.pk).exists()
            assert self.client.delete(local).status_code == 204
            assert not ReferenceBinding.objects.filter(pk=binding.pk).exists()
            assert self.client.delete(local).status_code == 404
        assert retire.call_count == 2
        assert retire.call_args.kwargs["binding"] == binding.pk

    def test_incoming_source_route_bindings_and_project_permissions(self):
        source = self.client.post(
            self.url("incoming/sources/"),
            {"name": "Payments", "provider": "custom", "routing": "rules"},
            format="json",
        )
        self.assertEqual(source.status_code, 201, source.data)
        source_id = source.data["id"]
        self.assertTrue(source.data["signing_secret"])
        fetched = self.client.get(self.url("incoming/sources/"))
        self.assertEqual(fetched.status_code, 200)
        self.assertNotIn("signing_secret", str(fetched.data))
        stored = IncomingSource.objects.get(pk=source_id)
        self.assertNotEqual(stored.signing_secret, source.data["signing_secret"])
        self.assertEqual(stored.get_signing_secret(), source.data["signing_secret"])
        route = self.client.post(
            self.url("incoming/routes/"),
            {
                "source": source_id,
                "endpoint": str(self.endpoint.pk),
                "event_pattern": "payment.*",
            },
            format="json",
        )
        self.assertEqual(route.status_code, 201, route.data)
        self.assertTrue(EventRoute.objects.filter(pk=route.data["id"]).exists())
        self.assertEqual(
            self.client.post(
                self.url("incoming/routes/"),
                {
                    "source": source_id,
                    "endpoint": str(self.staging_endpoint.pk),
                    "event_pattern": "payment.*",
                },
                format="json",
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                self.url("incoming/sources/", project=self.foreign.pk)
            ).status_code,
            404,
        )
        self.as_user(self.viewer)
        self.assertEqual(
            self.client.post(
                self.url("incoming/sources/"),
                {"name": "Viewer source", "provider": "custom", "routing": "rules"},
                format="json",
            ).status_code,
            403,
        )

    def test_reference_registration_and_stripe_secret_handling(self):
        stripe = self.client.post(
            self.url("incoming/sources/"),
            {"name": "Stripe", "provider": "stripe", "routing": "rules"},
            format="json",
        )
        self.assertEqual(stripe.status_code, 201, stripe.data)
        self.assertFalse(stripe.data["is_active"])
        activated = self.client.post(
            self.url(f"incoming/sources/{stripe.data['id']}/secret/"),
            {"signing_secret": "whsec_fake_testing_value"},
            format="json",
        )
        self.assertEqual(activated.status_code, 200, activated.data)
        self.assertTrue(IncomingSource.objects.get(pk=stripe.data["id"]).is_active)
        reference = self.client.post(
            self.url("incoming/sources/"),
            {"name": "References", "provider": "custom", "routing": "reference"},
            format="json",
        )
        self.assertEqual(reference.status_code, 201, reference.data)
        source_id = reference.data["id"]
        bind = self.client.post(
            self.url("incoming/bindings/"),
            {
                "source": source_id,
                "endpoint": str(self.endpoint.pk),
                "reference": "order_123",
            },
            format="json",
        )
        self.assertEqual(bind.status_code, 201, bind.data)
        self.assertTrue(ReferenceBinding.objects.filter(pk=bind.data["id"]).exists())
        key = self.client.post(
            self.url("incoming/registration-keys/"),
            {
                "source": source_id,
                "endpoint": str(self.endpoint.pk),
                "name": "Booking app",
                "expires_days": 30,
            },
            format="json",
        )
        self.assertEqual(key.status_code, 201, key.data)
        self.assertTrue(key.data["key"].startswith("whrr_"))
        revoked = self.client.post(
            self.url(f"incoming/registration-keys/{key.data['id']}/revoke/"),
            {},
            format="json",
        )
        self.assertEqual(revoked.status_code, 200, revoked.data)

    def test_destination_delivery_contract_hides_credential_and_scopes_project(self):
        grant_test_team(self.production.account, self.production)
        url = self.url(f"destinations/{self.endpoint.pk}/delivery/")
        defaults = self.client.get(url)
        self.assertEqual(defaults.status_code, 200, defaults.data)
        self.assertEqual(defaults.data["payload_format"], "envelope")
        self.assertFalse(defaults.data["credential_configured"])
        updated = self.client.post(
            url,
            {
                "payload_format": "raw",
                "field_map": {},
                "auth_mode": "bearer",
                "credential": "receiver-test-token",
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertTrue(updated.data["credential_configured"])
        self.assertNotIn("receiver-test-token", str(updated.data))
        fetched = self.client.get(url)
        self.assertEqual(fetched.status_code, 200, fetched.data)
        self.assertNotIn("receiver-test-token", str(fetched.data))
        other = self.url(f"destinations/{self.staging_endpoint.pk}/delivery/")
        self.assertEqual(self.client.get(other).status_code, 404)
        self.as_user(self.viewer)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(
            self.client.post(
                url,
                {
                    "payload_format": "raw",
                    "auth_mode": "signed",
                },
                format="json",
            ).status_code,
            403,
        )
