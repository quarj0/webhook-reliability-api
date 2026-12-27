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
        result = capacity_selection(capacity_catalog(), resources={"project_sources": 105},
                                    enterprise_features=[])
        self.assertEqual(result["standard_fit"], "free")
        self.assertEqual(result["unlimited_resources"], ["project_sources"])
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
                    "apps.alerts.channels.workspace_entitlement",
                    return_value=SimpleNamespace(plan=plan),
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
                patch("apps.alerts.channels.workspace_entitlement") as old_entitlement,
            ):
                self.assertEqual(available_channels(SimpleNamespace(account_id="fixture")),expected)
                old_entitlement.assert_not_called()
