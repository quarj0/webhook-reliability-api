import base64
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from apps.alerts.channels import available_channels
from apps.billing.plan_policy import RESOURCE_LIMITS, active_project_limits, plan_resource_limits


class CanonicalPlanLimitsTests(SimpleTestCase):
    @override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False)
    def test_limits_are_defined_by_plan_not_the_deployment(self):
        self.assertFalse(hasattr(settings, "HOOKSTRIDE_TEAM_ACTIVE_PROJECT_LIMIT"))
        self.assertFalse(hasattr(settings, "HOOKSTRIDE_FLEX_ACTIVE_PROJECT_LIMIT"))
        self.assertFalse(hasattr(settings, "HOOKSTRIDE_SLACK_ALERT_PLANS"))
        self.assertEqual(active_project_limits(), {"free": 1, "flex": 3, "team": 10})
        for resource, suffix in (
            ("active_api_keys", "ACTIVE_API_KEY_LIMIT"),
            ("active_destinations", "ACTIVE_DESTINATION_LIMIT"),
            ("active_sources", "ACTIVE_SOURCE_LIMIT"),
            ("active_routes", "ACTIVE_ROUTE_LIMIT"),
            ("reference_bindings", "REFERENCE_BINDING_LIMIT"),
            ("registration_keys", "REGISTRATION_KEY_LIMIT"),
        ):
            with self.subTest(resource=resource):
                self.assertEqual(
                    plan_resource_limits(resource, suffix),
                    {
                        **{plan: limits[resource] for plan, limits in RESOURCE_LIMITS.items()},
                        "custom":RESOURCE_LIMITS["team"][resource],
                    },
                )

    @override_settings(HOOKSTRIDE_FREE_ACTIVE_SOURCE_LIMIT=0,
                       HOOKSTRIDE_FLEX_ACTIVE_SOURCE_LIMIT=1,
                       HOOKSTRIDE_TEAM_ACTIVE_SOURCE_LIMIT=2)
    def test_source_connections_do_not_consume_plan_capacity(self):
        from apps.billing.capacity_quote import capacity_catalog, capacity_selection

        self.assertEqual(plan_resource_limits("active_sources", "ACTIVE_SOURCE_LIMIT"),
                         {"free": None, "flex": None, "team": None, "custom": None})
        result = capacity_selection(
            capacity_catalog(), resources={"project_sources": 105, "project_api_keys": 50},
            enterprise_features=[],
        )
        self.assertEqual(result["unlimited_resources"], ["project_api_keys", "project_sources"])
        self.assertIs(result["payment_available"], False)

    @override_settings(
        HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
        WEBHOOK_EGRESS_PROXY="http://egress.example.test",
        WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"x" * 32).decode("ascii"),
    )
    def test_notification_channels_follow_plan_without_deployment_switches(self):
        for plan, expected in (
            ("free", []),
            ("flex", ["slack"]),
            ("team", ["slack", "webhook"]),
        ):
            with (
                self.subTest(plan=plan),
                patch("apps.alerts.channels.verified_versioned_resource_plan",return_value=None),
                patch(
                    "apps.alerts.channels.feature_tier",
                    return_value=plan,
                ),
            ):
                self.assertEqual(available_channels(SimpleNamespace(account_id="fixture")),expected)
        # Versioned entitlement is exact paid plan identity, independent of
        # the old deployment feature toggle or old subscription projection.
        for state,expected in (
            (("custom",15),["slack","webhook"]),
            (("flex",1),["slack"]),
            (("unavailable",None),[]),
        ):
            with (
                self.subTest(state=state),
                patch("apps.alerts.channels.verified_versioned_resource_plan",return_value=state),
                patch("apps.alerts.channels.feature_tier") as old_entitlement,
            ):
                self.assertEqual(available_channels(SimpleNamespace(account_id="fixture")),expected)
                old_entitlement.assert_not_called()


    def test_four_tier_feature_distribution(self):
        from apps.billing.plan_policy import (
            SUPPORT_TIERS,
            commercial_features,
            polling_consumer_group_limit,
        )

        all_plans = {
            "manual_replay", "automatic_retries", "local_forwarding", "email_alerts",
        }
        flex = all_plans | {
            "automatic_replay", "bulk_replay", "customer_portal", "white_label_portal",
            "advanced_routing", "payload_transformations", "mtls", "slack_alerts",
        }
        team = flex | {
            "scheduled_replay", "custom_portal_domain", "custom_webhook_alerts",
            "advanced_analytics", "advanced_recovery", "saml_sso", "audit_export",
        }
        for plan, allowed, groups, support in (
            ("free", all_plans, 1, "limited"),
            ("flex", flex, 3, "standard"),
            ("team", team, 10, "priority"),
            ("custom", team, 10, "priority"),
        ):
            with self.subTest(plan=plan):
                features = commercial_features(plan)
                self.assertEqual({key for key in team if features[key]}, allowed)
                self.assertEqual(features["portal_domain_addon"], plan == "flex")
                self.assertEqual(polling_consumer_group_limit(plan), groups)
                self.assertEqual(SUPPORT_TIERS[plan], support)
                self.assertEqual(features["priority_support"], support == "priority")


    def test_versioned_commercial_identity_does_not_fallback_to_written_or_legacy(self):
        from apps.billing.workspace_entitlements import (
            WorkspacePlanUnavailable,
            commercial_plan,
            feature_tier,
        )

        for state, plan, tier in (
            (("custom", 15), "custom", "team"),
            (("team", 10), "team", "team"),
            (("flex", 1), "flex", "flex"),
            (("free", 1), "free", "free"),
        ):
            with patch(
                "apps.billing.workspace_entitlements.verified_versioned_resource_plan",
                return_value=state,
            ), patch("apps.billing.enterprise_contracts.active_enterprise_contract") as old:
                self.assertEqual(commercial_plan("fixture"), plan)
                self.assertEqual(feature_tier("fixture"), tier)
                old.assert_not_called()
        with patch(
            "apps.billing.workspace_entitlements.verified_versioned_resource_plan",
            return_value=("unavailable", None),
        ), patch("apps.billing.enterprise_contracts.active_enterprise_contract") as old:
            with self.assertRaises(WorkspacePlanUnavailable):
                commercial_plan("fixture")
            old.assert_not_called()


    def test_versioned_history_days_uses_exact_paid_terms_not_legacy(self):
        from apps.billing.workspace_entitlements import (
            WorkspacePlanUnavailable,
            history_days,
        )

        with (
            patch("apps.billing.workspace_entitlements.verified_versioned_resource_plan",
                  return_value=("custom", 15)),
            patch("apps.billing.custom_runtime.custom_workspace_active_terms",
                  return_value={"retention_days": 120}),
            patch("apps.billing.enterprise_contracts.active_enterprise_contract") as old,
        ):
            self.assertEqual(history_days("fixture"), 120)
            old.assert_not_called()
        for plan, days in (("free", 7), ("flex", 30), ("team", 90)):
            with (
                self.subTest(plan=plan),
                patch("apps.billing.workspace_entitlements.verified_versioned_resource_plan",
                      return_value=(plan, 1)),
                patch("apps.billing.enterprise_contracts.active_enterprise_contract") as old,
            ):
                self.assertEqual(history_days("fixture"), days)
                old.assert_not_called()
        with (
            patch("apps.billing.workspace_entitlements.verified_versioned_resource_plan",
                  return_value=("custom", 15)),
            patch("apps.billing.custom_runtime.custom_workspace_active_terms", return_value=None),
            self.assertRaises(WorkspacePlanUnavailable),
        ):
            history_days("fixture")
