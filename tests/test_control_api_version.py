from django.test import SimpleTestCase, override_settings
from django.urls import Resolver404, resolve, reverse

from config.control_urls import control_urlpatterns, exclude_legacy_control_schema


class ControlAPIVersionTests(SimpleTestCase):
    @override_settings(CONTROL_V1_COMPAT_ENABLED=True)
    def test_v2_uses_the_same_views_and_reverse_is_canonical(self):
        urls = tuple(control_urlpatterns())
        for suffix in ("me/", "projects/", "auth/email/start/", "account/deletion/"):
            old = resolve("/control/v1/" + suffix, urlconf=urls)
            new = resolve("/control/v2/" + suffix, urlconf=urls)
            self.assertEqual(old.func.cls, new.func.cls)
        self.assertEqual(
            reverse("account-erasure-start", urlconf=urls),
            "/control/v2/account/deletion/",
        )

    @override_settings(CONTROL_V1_COMPAT_ENABLED=False)
    def test_retirement_unmounts_v1_entirely(self):
        urls = tuple(control_urlpatterns())
        with self.assertRaises(Resolver404):
            resolve("/control/v1/projects/", urlconf=urls)
        self.assertIsNotNone(resolve("/control/v2/projects/", urlconf=urls))
        self.assertEqual(
            reverse("account-erasure-start", urlconf=urls),
            "/control/v2/account/deletion/",
        )

    def test_both_deployment_urlconfs_expose_v2(self):
        for urlconf in ("config.urls", "config.api_urls"):
            self.assertIsNotNone(resolve("/control/v2/projects/", urlconf=urlconf))

    def test_schema_does_not_advertise_compatibility_urls(self):
        endpoints = [
            ("/control/v1/me/", "legacy", "GET", None),
            ("/control/v2/me/", "canonical", "GET", None),
            ("/api/v1/events/", "other", "POST", None),
        ]
        self.assertEqual(exclude_legacy_control_schema(endpoints), endpoints[1:])
