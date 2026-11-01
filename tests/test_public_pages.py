"""Public site regression coverage without database dependencies."""

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils.html import escape


class PublicSiteTests(SimpleTestCase):
    def test_landing_page_is_public_and_links_to_docs(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hookstride")
        self.assertContains(response, "signed webhooks")
        self.assertContains(response, "New to Hookstride? Start here.")
        self.assertContains(response, "Any application. Any meaningful event.")
        self.assertContains(response, "message.created")
        self.assertContains(response, "booking.confirmed")
        self.assertContains(response, "When should you use Hookstride?")
        self.assertNotContains(response, "WebSockets")
        self.assertContains(response, reverse("how-it-works"))
        self.assertContains(response, reverse("docs"))
        self.assertContains(response, reverse("privacy"))
        self.assertContains(response, reverse("terms"))
        self.assertContains(response, reverse("contact"))

    def test_how_it_works_is_public_and_describes_receiver_responsibilities(self):
        response = self.client.get(reverse("how-it-works"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "What is Hookstride?")
        self.assertContains(response, "Build or choose a receiver")
        self.assertContains(response, "at least once")
        self.assertContains(response, reverse("docs"))

    def test_public_information_pages(self):
        for name, title in (
            ("privacy", "Privacy Policy"),
            ("terms", "Terms of Service"),
            ("support", "Contact & Support"),
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                if name == "support":
                    self.assertContains(response, "Contact Hookstride")
                    self.assertNotContains(response, "Updated 31 October 2026")
                    self.assertNotContains(response, "ON THIS PAGE")
                else:
                    self.assertContains(response, escape(title))
                self.assertContains(response, "Hookstride")
                self.assertEqual(self.client.head(reverse(name)).status_code, 200)
                if name != "support":
                    self.assertEqual(self.client.post(reverse(name)).status_code, 405)

    def test_support_email_is_optional_and_escaped(self):
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"HOOKSTRIDE_SUPPORT_EMAIL": "help@example.com"}):
            response = self.client.get("/support/")
            self.assertContains(response, "mailto:help@example.com")

    def test_assets_are_discoverable(self):
        self.assertIsNotNone(finders.find("site/site.css"))
        self.assertIsNotNone(finders.find("site/mark.svg"))

    def test_contact_alias_and_policy_without_draft_warning(self):
        self.assertEqual(self.client.get("/contact/").status_code, 200)
        response = self.client.get("/contact/")
        self.assertContains(response, "How can we help?")
        self.assertContains(response, "Send us a message")
        self.assertNotContains(response, "Updated 31 October 2026")
        for name in ("privacy", "terms"):
            response = self.client.get(reverse(name))
            self.assertNotContains(response, "product policy draft")
            self.assertContains(response, "Contact &amp; Support")

    def test_public_pricing_is_visible(self):
        response = self.client.get("/")
        self.assertContains(response, "GHS 99")
        self.assertContains(response, "GHS 30")
        self.assertContains(response, "1,000 accepted events")
