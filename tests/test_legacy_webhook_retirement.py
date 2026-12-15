from django.test import SimpleTestCase, override_settings
from django.urls import Resolver404, resolve


class LegacyWebhookRetirementTests(SimpleTestCase):
    @override_settings(LEGACY_WEBHOOK_API_ENABLED=True)
    def test_execution_cannot_be_remounted_by_obsolete_setting(self):
        uid = "11111111-1111-1111-1111-111111111111"
        routes = [
            "/api/v1/events/",
            f"/api/v1/events/{uid}/",
            "/api/v1/delivery-metrics/",
            "/api/v1/stats/",
            "/api/v1/inbound-events/",
            f"/api/v1/inbound-events/{uid}/",
            "/api/v1/ingress-stats/",
            "/rapidapi/v1/stats/",
            f"/rapidapi/v1/events/{uid}/",
            "/api/v1/events/fanout/",
            f"/api/v1/events/{uid}/replay/",
            f"/api/v1/inbound-events/{uid}/redispatch/",
            f"/ingest/v1/{uid}/",
            "/ingest/v1/register-reference/",
            "/rapidapi/v1/events/",
            f"/rapidapi/v1/events/{uid}/replay/",
            "/app/events/test/",
            "/api/v2/events/",
            f"/ingest/v2/{uid}/",
        ]
        for version in ("v1", "v2"):
            base = f"/control/{version}/projects/{uid}/events/"
            routes.extend([base + "bulk-replay/", base + uid + "/replay/"])
        for urlconf in ("config.urls", "config.api_urls"):
            for route in routes:
                with self.subTest(urlconf=urlconf, route=route), self.assertRaises(Resolver404):
                    resolve(route, urlconf=urlconf)
            for route in (
                "/control/v2/projects/",
                f"/control/v2/projects/{uid}/events/",
                f"/control/v2/projects/{uid}/destinations/{uid}/go-test/",
                "/api/v1/billing/catalog/",
                "/billing/webhooks/paystack/",
                "/api/v1/endpoints/",
            ):
                with self.subTest(urlconf=urlconf, route=route):
                    self.assertIsNotNone(resolve(route, urlconf=urlconf))

    def test_celery_cannot_send_or_reschedule_customer_webhooks(self):
        from django.conf import settings
        from django.core.management import get_commands

        from config.celery import app

        app.loader.import_default_modules()
        for task in ("deliver_event", "reconcile_delivery_queue"):
            name = "apps.webhooks.tasks." + task
            self.assertNotIn(name, app.tasks)
            scheduled = {entry["task"] for entry in settings.CELERY_BEAT_SCHEDULE.values()}
            self.assertNotIn(name, scheduled)
        for command in ("run_delivery_recovery", "reconcile_deliveries"):
            self.assertNotIn(command, get_commands())
