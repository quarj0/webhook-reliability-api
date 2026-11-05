"""The API host serves no public-page HTML."""

from django.test import SimpleTestCase, override_settings


@override_settings(
    DEBUG=False,
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.voteeasy.net",
)
class PublicPageRoutingTests(SimpleTestCase):
    def test_api_root_returns_json(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["service"], "Hookstride API")
        self.assertEqual(response.headers["Content-Type"], "application/json")

    def test_public_pages_redirect_to_the_frontend(self):
        for path in (
            "/how-it-works/",
            "/privacy/",
            "/terms/",
            "/support/?topic=account",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response.headers["Location"],
                    f"https://hookstride.voteeasy.net{path}",
                )

    def test_contact_alias_redirects_to_frontend_support_page(self):
        response = self.client.get("/contact/?topic=account")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "https://hookstride.voteeasy.net/support/?topic=account",
        )

    def test_public_pages_do_not_accept_posted_html_forms(self):
        response = self.client.post("/contact/")

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "GET, HEAD")
