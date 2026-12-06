from django.conf import settings
from django.test import SimpleTestCase, override_settings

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
                    {plan: limits[resource] for plan, limits in RESOURCE_LIMITS.items()},
                )
