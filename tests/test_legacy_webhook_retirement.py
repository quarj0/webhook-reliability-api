from django.test import SimpleTestCase, override_settings
from django.urls import Resolver404, resolve

from config.control_urls import control_urlpatterns
from config.legacy_webhook_urls import legacy_webhook_urlpatterns


class LegacyWebhookRetirementTests(SimpleTestCase):
    execution_paths = (
        "/api/v1/billing/catalog/",
        "/api/v1/events/",
        "/api/v1/events/fanout/",
        "/api/v1/events/11111111-1111-1111-1111-111111111111/replay/",
        "/api/v1/inbound-events/11111111-1111-1111-1111-111111111111/redispatch/",
        "/ingest/v1/11111111-1111-1111-1111-111111111111/",
        "/ingest/v1/register-reference/",
    )

    @override_settings(LEGACY_WEBHOOK_API_ENABLED=True)
    def test_compatibility_mounts_legacy_execution(self):
        urls = tuple(legacy_webhook_urlpatterns())
        for route in self.execution_paths:
            self.assertIsNotNone(resolve(route, urlconf=urls))

    @override_settings(LEGACY_WEBHOOK_API_ENABLED=False, CONTROL_V1_COMPAT_ENABLED=False)
    def test_retirement_unmounts_old_execution_and_retains_control_v2(self):
        urls = tuple(legacy_webhook_urlpatterns() + control_urlpatterns())
        for route in (*self.execution_paths, "/control/v1/projects/"):
            with self.assertRaises(Resolver404):
                resolve(route, urlconf=urls)
        self.assertIsNotNone(resolve("/control/v2/projects/", urlconf=urls))
        self.assertIsNotNone(resolve("/control/v2/billing/catalog/", urlconf=urls))
        with self.assertRaises(Resolver404):
            resolve("/api/v2/events/", urlconf=urls)
