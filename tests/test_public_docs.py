"""Public Webhook Reliability developer documentation contract."""

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, override_settings
from django.urls import reverse


# Unit tests do not run collectstatic. Production serves hashed static
# assets from WhiteNoise after the Docker image has collected them.
@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class PublicDocsTests(SimpleTestCase):
    def test_documentation_home_is_public_and_branded(self):
        response = self.client.get("/docs/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Webhook Reliability API")
        self.assertContains(response, "Every event,")
        self.assertContains(response, 'id="search-trigger"')
        self.assertContains(response, 'id="api-nav"')
        self.assertContains(response, 'id="example-code"')
        self.assertContains(response, 'href="/docs/swagger/"')
        self.assertContains(response, 'href="/schema/?format=json"')
        self.assertContains(response, 'href="/status/"')
        self.assertNotContains(response, "Lodvex API")
        self.assertNotContains(response, "Neon", status_code=200)

    def test_all_documented_guides_are_navigable(self):
        response = self.client.get("/docs/")
        for page in (
            "overview",
            "quickstart",
            "authentication",
            "outbound",
            "inbound",
            "routing",
            "references",
            "signatures",
            "lifecycle",
            "replay",
            "errors",
            "reference",
        ):
            with self.subTest(page=page):
                self.assertContains(response, f'data-page="{page}"')
                self.assertContains(response, f'href="#{page}"')

    def test_public_docs_assets_exist(self):
        self.assertIsNotNone(finders.find("docs/site.css"))
        self.assertIsNotNone(finders.find("docs/site.js"))

    def test_swagger_remains_available_at_separate_route(self):
        self.assertEqual(reverse("docs"), "/docs/")
        self.assertEqual(reverse("swagger-ui"), "/docs/swagger/")
        response = self.client.get("/docs/swagger/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "swagger", status_code=200)

    def test_public_openapi_json_remains_available(self):
        response = self.client.get("/schema/?format=json")
        self.assertEqual(response.status_code, 200)
        schema = response.json()
        paths = schema.get("paths", {})
        self.assertIn("/api/v1/events/", paths)
        self.assertIn("/api/v1/sources/", paths)
        self.assertIn("/control/v1/auth/register/", paths)
