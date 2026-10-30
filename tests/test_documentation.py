"""Regression coverage for the native documentation, without Swagger UI."""

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import resolve

from config.docs import get_catalog


class DocumentationTests(SimpleTestCase):
    def test_docs_are_public_and_server_rendered(self):
        response = self.client.get("/docs/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Every event.")
        self.assertContains(response, "Integrate in three steps")
        self.assertContains(response, "One API key for your app")
        self.assertContains(response, "/app/register/")
        self.assertContains(response, "Account API (advanced)")
        self.assertContains(response, "Webhook API")
        self.assertContains(response, 'id="post-api-v1-events"')
        self.assertContains(response, "Idempotency-Key")
        self.assertContains(response, "JavaScript")
        self.assertContains(response, "Python")
        self.assertNotContains(response, "swagger-ui")
        self.assertNotContains(response, "Swagger UI")
        self.assertNotContains(response, "Keep credentials server-side")
        self.assertNotContains(response, "RapidAPI integration")

    def test_home_shows_the_same_documentation(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Developer Docs")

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
        self.assertEqual(len(catalog["endpoints"]), 24)
        groups = {entry["group"] for entry in catalog["endpoints"]}
        self.assertEqual(groups, {"control", "webhook"})
        self.assertEqual(
            len({(entry["method"], entry["path"]) for entry in catalog["endpoints"]}),
            24,
        )

    def test_static_assets_are_discoverable(self):
        self.assertIsNotNone(finders.find("docs/docs.css"))
        self.assertIsNotNone(finders.find("docs/docs.js"))
