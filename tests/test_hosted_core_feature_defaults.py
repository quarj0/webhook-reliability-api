from pathlib import Path
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[1]


class HostedCoreFeatureDefaultsTests(TestCase):
    def test_django_hosted_staging_requires_erasure_and_plan_policy(self):
        for filename in (
            "docker-compose.coolify.staging.yml",
            "docker-compose.coolify.staging.registry.yml",
        ):
            with self.subTest(filename=filename):
                source = (ROOT / filename).read_text()
                self.assertIn('  HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED: "1"\n', source)
                self.assertIn('  HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED: "1"\n', source)
                self.assertNotIn("${HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED", source)
                self.assertNotIn("${HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED", source)

    def test_go_staging_uses_same_plan_policy(self):
        for filename in (
            "docker-compose.go-staging.yml",
            "docker-compose.go-staging.registry.yml",
        ):
            with self.subTest(filename=filename):
                source = (ROOT / filename).read_text()
                self.assertIn('      HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED: "1"\n', source)
                self.assertNotIn("${HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED", source)
