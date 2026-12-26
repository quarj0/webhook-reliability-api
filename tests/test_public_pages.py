"""The API host serves no public-page HTML."""

from urllib.parse import parse_qs, urlsplit

from django.test import RequestFactory, SimpleTestCase, override_settings

from config.public_pages import support


@override_settings(
    DEBUG=False,
    HOOKSTRIDE_FRONTEND_ORIGIN="https://hookstride.com",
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
                    f"https://hookstride.com{path}",
                )

    def test_contact_alias_redirects_to_frontend_support_page(self):
        response = self.client.get("/contact/?topic=account")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.headers["Location"],
            "https://hookstride.com/support/?topic=account",
        )

    def test_public_pages_do_not_accept_posted_html_forms(self):
        response = self.client.post("/contact/")

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "GET, HEAD")

    def test_public_redirect_never_uses_request_path_host_or_query_as_origin(self):
        request = RequestFactory().get(
            "/support/?topic=account&next=https%3A%2F%2Fexternal.example%2F%23fragment"
            "&next=%2F%2Fexternal.example&topic=billing",
            HTTP_HOST="external.example",
        )
        # Simulate an upstream path rewrite while the literal support handler
        # remains selected. Request paths cannot affect the destination.
        request.path = "//external.example"
        location = urlsplit(support(request)["Location"])
        self.assertEqual((location.scheme, location.netloc, location.path),
                         ("https", "hookstride.com", "/support/"))
        self.assertEqual(location.fragment, "")
        self.assertEqual(parse_qs(location.query), {
            "topic": ["account", "billing"],
            "next": ["https://external.example/#fragment", "//external.example"],
        })
