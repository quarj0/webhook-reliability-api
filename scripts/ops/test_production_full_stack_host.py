"""Policy checks for explicit full-stack scope and unsafe change refusal."""
import unittest

from production_full_stack_host import supported_paths


class ScopeTests(unittest.TestCase):
    def test_schema_neutral_application_release(self):
        self.assertTrue(supported_paths({
            "apps/webhooks/usage.py", "apps/ingress/views.py", "uv.lock",
            ".github/workflows/ci.yml", "frontend/src/app/docs/page.tsx",
            "scripts/ops/production_full_stack_host.py",
        }))

    def test_blocks_unknown_infrastructure_and_go_authority(self):
        for path in (
            "Dockerfile", "deploy/egress/start_worker.py", "docker-compose.coolify.yml",
            "config/settings.py", "apps/webhooks/migrations/9999_change.py",
            "workers/go-worker/main.go", "apps/webhooks/claim_authority.py",
            "scripts/ops/unknown_tool.py",
        ):
            with self.subTest(path=path):
                self.assertFalse(supported_paths({"apps/webhooks/views.py", path}))


if __name__ == "__main__":
    unittest.main()
