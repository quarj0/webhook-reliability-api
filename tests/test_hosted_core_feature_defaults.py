from pathlib import Path
from unittest import TestCase

from config.hosted_policy import COMMON, CONTROL, mandatory_feature

ROOT = Path(__file__).resolve().parents[1]


class HostedCoreFeatureDefaultsTests(TestCase):
    def test_application_owns_hosted_feature_policy(self):
        for name in CONTROL:
            self.assertTrue(mandatory_feature("hosted-control", name))
            self.assertFalse(mandatory_feature("", name))
            self.assertEqual(mandatory_feature("hosted-publisher", name), name in COMMON)
        self.assertFalse(mandatory_feature("hosted-control", "WEBHOOK_LOCAL_FORWARDING_ENABLED"))

    def test_hosted_django_compose_only_selects_service_identity(self):
        for filename in (
            "docker-compose.coolify.staging.yml",
            "docker-compose.coolify.staging.registry.yml",
        ):
            with self.subTest(filename=filename):
                source = (ROOT / filename).read_text()
                self.assertIn("HOOKSTRIDE_RUNTIME_ROLE: hosted-control", source)
                for name in CONTROL:
                    self.assertNotIn(f"{name}:", source)

    def test_hosted_go_publisher_and_api_do_not_use_product_toggles(self):
        for filename in (
            "docker-compose.go-staging.yml",
            "docker-compose.go-staging.registry.yml",
        ):
            with self.subTest(filename=filename):
                source = (ROOT / filename).read_text()
                self.assertIn("HOOKSTRIDE_RUNTIME_ROLE: hosted-publisher", source)
                self.assertIn("HOOKSTRIDE_RUNTIME_ROLE: hosted-api", source)
                self.assertIn('command: ["serve-public-ingress"]', source)
                for name in COMMON | {"HOOKSTRIDE_GO_PUBLIC_API_ENABLED"}:
                    self.assertNotIn(f"{name}:", source)

    def test_removed_hosted_environment_variables_stay_out_of_manifests(self):
        obsolete = CONTROL | {
            "HOOKSTRIDE_GO_INBOUND_CONFIG_FILE",
            "HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID",
        }
        for filename in (
            "docker-compose.coolify.staging.yml",
            "docker-compose.coolify.staging.registry.yml",
            "docker-compose.go-staging.yml",
            "docker-compose.go-staging.registry.yml",
        ):
            with self.subTest(filename=filename):
                source = (ROOT / filename).read_text()
                for name in obsolete:
                    self.assertNotIn(f"{name}:", source)
