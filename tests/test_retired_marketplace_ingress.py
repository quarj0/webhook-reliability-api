"""Retired marketplace ingress cannot provision or authenticate a tenant."""

from django.test import TestCase


class RetiredMarketplaceIngressTests(TestCase):
    def test_old_public_routes_are_not_registered(self):
        for path in (
            "/rapidapi/v1/project/",
            "/rapidapi/v1/events/",
            "/rapidapi/v1/usage/",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.client.post(path, data={}).status_code, 404)
