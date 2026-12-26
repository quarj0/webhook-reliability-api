"""Regression coverage for the native documentation, without Swagger UI."""

from html import unescape

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, override_settings
from django.urls import resolve
from django.utils.html import strip_tags

from config.docs import get_catalog, get_legacy_catalog


def _visible_text(response):
    """Compare browser-visible copy independently of HTML line wrapping."""
    return " ".join(unescape(strip_tags(response.content.decode("utf-8"))).split())


class DocumentationTests(SimpleTestCase):
    @override_settings(LEGACY_WEBHOOK_API_ENABLED=True)
    def test_docs_are_public_and_server_rendered(self):
        response = self.client.get("/docs/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Every event.")
        self.assertContains(response, "Integrate in three steps")
        self.assertContains(response, "One API key for your app")
        self.assertContains(response, "Which keys go where?")
        self.assertContains(response, "Use Hookstride for any backend event")
        self.assertContains(response, "Reliable events between backend services")
        self.assertNotContains(response, "WebSockets")
        self.assertContains(response, "message.created")
        self.assertContains(response, "booking.confirmed")
        self.assertContains(response, "task.updated")
        self.assertContains(response, "device.alert")
        self.assertContains(response, "Delivery is asynchronous and at least once")
        self.assertContains(response, "Stripe webhook signing secret")
        self.assertIn("Connect events from other services", _visible_text(response))
        self.assertIn("verify its native signature in your backend", _visible_text(response))
        self.assertNotIn("What about PayPal or Didit?", _visible_text(response))
        self.assertContains(response, "What is Hookstride, and when should you use it?")
        self.assertContains(response, "Send an event from your backend")
        self.assertContains(response, "Build the destination that gets the webhook")
        self.assertContains(response, "HOOKSTRIDE_SIGNING_SECRET")
        self.assertContains(response, "FastAPI / Python receiver example")
        self.assertContains(response, "Express / Node.js receiver example")
        self.assertContains(response, "Laravel / PHP receiver example")
        self.assertContains(response, "/how-it-works/")
        self.assertContains(response, "/app/register/")
        self.assertContains(response, "Account API (advanced)")
        self.assertContains(response, "Webhook API")
        self.assertContains(response, 'id="post-api-v1-events"')
        self.assertContains(
            response,
            "This reference describes the v1 webhook contract while legacy routes are enabled",
        )
        self.assertContains(response, "Idempotency-Key")
        self.assertContains(response, "JavaScript")
        self.assertContains(response, "Python")
        self.assertNotContains(response, "swagger-ui")
        self.assertNotContains(response, "Swagger UI")
        self.assertNotContains(response, "Keep credentials server-side")

    def test_api_root_is_json_not_a_landing_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["service"], "Hookstride API")

    def test_how_it_works_redirects_to_the_frontend(self):
        response = self.client.get("/how-it-works/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "https://hookstride.com/how-it-works/",
        )
        self.assertEqual(self.client.head("/how-it-works/").status_code, 302)
        self.assertEqual(self.client.post("/how-it-works/").status_code, 405)

    def test_docs_include_cli_and_console_quickstart(self):
        response = self.client.get("/docs/")
        self.assertContains(response, 'id="cli-console"')
        self.assertContains(response, 'href="#cli-console"')
        self.assertContains(response, 'id="guide-cli-install"')
        self.assertContains(response, 'id="guide-cli-commands"')
        self.assertContains(response, 'id="guide-console-commands"')
        self.assertContains(response, "uv tool install hookstride-cli")
        self.assertNotContains(response, "git+https://github.com/")
        self.assertNotContains(response, "backend-dev#subdirectory=cli")
        self.assertContains(response, "hookstride --env production projects list")
        self.assertContains(response, "hookstride --env production console")
        self.assertContains(response, "Control API token")

    def test_quickstart_uses_neutral_booking_event(self):
        response = self.client.get("/docs/")
        self.assertContains(response, "booking-BK-1042-confirmed")
        self.assertContains(response, "notify_booking_confirmed(booking)")
        self.assertContains(response, "booking.confirmed")
        self.assertNotContains(response, "Copy cURL: send an order-paid event")

    def test_receiver_examples_use_the_signed_envelope_id(self):
        response = self.client.get("/docs/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'envelope.get("id") != event_id')
        self.assertContains(response, "envelope.id !== eventId")
        self.assertContains(response, "$envelope['id'] !== $eventId")
        self.assertContains(response, "deduplicate by the verified JSON ID")

    @override_settings(WEBHOOK_INGRESS_ENABLED=False)
    def test_provider_guide_does_not_advertise_disabled_connections(self):
        response = self.client.get("/docs/")
        self.assertContains(response, "disabled in this deployment")
        self.assertNotIn("Save secret & activate", _visible_text(response))
        self.assertNotContains(response, "voteeasy.net")

    @override_settings(WEBHOOK_INGRESS_ENABLED=True, LEGACY_WEBHOOK_API_ENABLED=True)
    def test_provider_guide_explains_two_stage_stripe_setup(self):
        response = self.client.get("/docs/")
        self.assertContains(
            response, "create the incoming source with the signing secret blank"
        )
        self.assertIn("Save secret & activate", _visible_text(response))
        self.assertContains(response, "whsec_")
        self.assertContains(response, "whsec_")
        self.assertContains(response, "full-access")
        self.assertContains(response, "legacy")
        self.assertContains(response, "Create an HTTPS destination")
        self.assertContains(response, "/api/v1/endpoints/")
        self.assertContains(response, "/api/v1/routes/")
        self.assertContains(
            response, '"source":"SOURCE_UUID","endpoint":"DESTINATION_UUID"'
        )
        self.assertContains(response, "routed: 0")
        self.assertContains(response, "Activate only after the destination, route")

    def test_documentation_templates_do_not_leak_unrendered_variables(self):
        content = self.client.get("/docs/").content.decode("utf-8")
        self.assertNotRegex(content, r"\{\{\s*endpoint\.(?:method|title)\s*\}\}")
        self.assertNotRegex(content, r"\{\{\s*api_version\s*\}\}")
        self.assertIn("v1", content)

    def test_docs_support_head_but_not_post(self):
        self.assertEqual(self.client.head("/docs/").status_code, 200)
        self.assertEqual(self.client.post("/docs/").status_code, 405)

    def test_swagger_routes_are_not_registered(self):
        self.assertEqual(self.client.get("/swagger/").status_code, 404)
        self.assertEqual(self.client.get("/swagger-ui/").status_code, 404)
        self.assertEqual(resolve("/docs/").url_name, "docs")
        self.assertEqual(self.client.get("/schema/").status_code, 404)

    def test_reference_covers_both_api_families(self):
        catalog = get_catalog()
        groups = {entry["group"] for entry in catalog["endpoints"]}
        self.assertEqual(groups, {"control", "webhook", "ingress"})
        self.assertEqual(catalog["version"], "v2")
        self.assertTrue(all("/v1/" not in entry["path"] for entry in catalog["endpoints"]))
        endpoints = {(entry["method"], entry["path"]) for entry in catalog["endpoints"]}
        self.assertEqual(len(endpoints), len(catalog["endpoints"]))
        self.assertIn(("POST", "/control/v2/auth/google/verify/"), endpoints)

    @override_settings(WEBHOOK_INGRESS_ENABLED=False)
    def test_inbound_reference_is_hidden_by_default(self):
        response = self.client.get("/docs/")
        self.assertNotContains(response, "One URL. Multiple destinations.")
        self.assertNotContains(response, "/api/v1/sources/")

    @override_settings(WEBHOOK_INGRESS_ENABLED=True, LEGACY_WEBHOOK_API_ENABLED=True)
    def test_inbound_reference_is_visible_when_enabled(self):
        response = self.client.get("/docs/")
        self.assertContains(response, "One URL. Multiple destinations.")
        self.assertContains(response, "/api/v1/sources/")
        self.assertContains(response, "Trusted reference")
        self.assertContains(response, "Register an application reference")
        self.assertContains(response, "REGISTRATION_KEY")
        self.assertNotContains(response, "Swagger UI")

    def test_legacy_reference_is_preserved_until_cutover(self):
        catalog = get_legacy_catalog()
        self.assertEqual(catalog["version"], "v1")
        endpoints = {(entry["method"], entry["path"]) for entry in catalog["endpoints"]}
        self.assertIn(("POST", "/api/v1/events/"), endpoints)
        self.assertIn(("POST", "/ingest/v1/register-reference/"), endpoints)
        self.assertIn(("POST", "/control/v2/auth/google/verify/"), endpoints)

        # Both caches may already be warm; the per-request route gate chooses the contract.
        for legacy_enabled in (True, False, True):
            with self.subTest(legacy_enabled=legacy_enabled):
                with override_settings(
                    LEGACY_WEBHOOK_API_ENABLED=legacy_enabled,
                    WEBHOOK_INGRESS_ENABLED=True,
                ):
                    response = self.client.get("/docs/")
                if legacy_enabled:
                    self.assertContains(response, 'id="post-api-v1-events"')
                    self.assertContains(response, 'id="post-ingest-v1-register-reference"')
                    self.assertContains(response, 'href="#post-ingest-v1-register-reference"')
                    self.assertContains(response, "/api/v1/events/")
                    self.assertNotContains(response, 'id="post-api-v2-events"')
                else:
                    self.assertContains(response, 'id="post-api-v2-events"')
                    self.assertContains(
                        response, 'id="post-control-v2-projects-project-id-incoming-bindings"'
                    )
                    self.assertContains(
                        response, 'href="#post-control-v2-projects-project-id-incoming-bindings"'
                    )
                    self.assertContains(response, "/api/v2/events/")
                    self.assertNotContains(response, "/api/v1/events/")
                    self.assertNotContains(response, "/api/v1/sources/")
                    self.assertNotContains(response, "/ingest/v1/")
                    self.assertNotContains(response, 'id="post-api-v1-events"')
                self.assertContains(response, "Idempotency-Key")

    def test_provider_enum_names_match_model_choice_sets(self):
        # The fail-on-warn schema check requires disambiguated provider choices.
        from django.conf import settings

        from apps.controlplane.models import ProjectSubscription
        from apps.ingress.models import IncomingSource

        overrides = settings.SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]
        self.assertEqual(
            overrides["IncomingSourceProviderEnum"],
            list(IncomingSource.Provider.choices),
        )
        self.assertEqual(
            overrides["SubscriptionProviderEnum"],
            list(ProjectSubscription.Provider.choices),
        )

    def test_static_assets_are_discoverable(self):
        self.assertIsNotNone(finders.find("docs/docs.css"))
        self.assertIsNotNone(finders.find("docs/docs.js"))
