"""Regression tests for portable application release scope."""
import hashlib
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from production_application_scope import (
    BUILD_INPUT_BLOBS,
    IGNORE_BLOBS,
    application_scope,
    build_isolation_candidates,
    isolated_build_paths,
)


class ApplicationScopeTests(unittest.TestCase):
    def test_routine_feature_needs_no_host_allowlist(self):
        self.assertTrue(application_scope({
            "apps/new_feature/views.py", "config/api_urls.py",
            "dataplane/internal/delivery/worker.go", "docs/new-guide.md",
            "frontend/src/page.tsx", "uv.lock",
            ".github/workflows/main-dashboard-compatibility-postgres.yml",
        }))

    def test_privileged_changes_keep_prior_guards(self):
        for path in ("config/settings.py", "config/settings_prod.py",
                     "apps/example/authority.py", "apps/example/handoff.py",
                     "dataplane/internal/authority.go", "dataplane/schema.go",
                     "scripts/ops/production_forward_manifest.py",
                     "dataplane/dashboard_revision_counters_draft.sql"):
            with self.subTest(path=path):
                self.assertFalse(application_scope({path}))
        self.assertTrue(application_scope({"config/settings.py"}, reviewed_settings=True))
        self.assertFalse(application_scope({"config/settings_prod.py"}, reviewed_settings=True))

    def test_build_context_contracts_match_repository_files(self):
        root = Path(__file__).resolve().parents[2]
        for path, expected in IGNORE_BLOBS.items():
            data = (root / path).read_bytes()
            blob = b"blob " + str(len(data)).encode() + bytes(1) + data
            self.assertEqual(hashlib.sha1(blob).hexdigest(), expected, path)

    def test_build_exclusions_require_both_exact_ignore_files(self):
        paths = {
            "dataplane/new_observation_draft.sql",
            "ops/reliability/cloudflare/package.json",
            "dataplane/render_observation_contract.py",
            "dataplane/production_new_table.sql",
            "ops/reliability/cloudflare/.env",
        }
        contracts = {**IGNORE_BLOBS, **BUILD_INPUT_BLOBS}
        tree = {path: ("blob", "100644", sha) for path, sha in contracts.items()}
        script = "scripts/ci/production-go-images.sh"
        tree[script] = ("blob", "100755", BUILD_INPUT_BLOBS[script])
        self.assertEqual(isolated_build_paths(paths, tree), {
            "dataplane/new_observation_draft.sql",
            "ops/reliability/cloudflare/package.json",
            "dataplane/render_observation_contract.py",
        })
        tree[script] = ("blob", "100644", BUILD_INPUT_BLOBS[script])
        self.assertEqual(isolated_build_paths(paths, tree), set())
        tree[script] = ("blob", "100755", BUILD_INPUT_BLOBS[script])
        override = "dataplane/Dockerfile.dockerignore"
        tree[override] = ("blob", "100644", "a" * 40)
        self.assertEqual(isolated_build_paths(paths, tree), set())
        tree.pop(override)
        tree.pop("scripts/ci/rootless-docker.sh")
        self.assertEqual(isolated_build_paths(paths, tree), set())
        tree.pop(".dockerignore")
        self.assertEqual(isolated_build_paths(paths, tree), set())
        self.assertEqual(build_isolation_candidates({
            "dataplane/production_new_table.sql",
            "dataplane/production_timing_history_v2_draft.sql",
        }), set())

    def test_django_migrations_remain_subject_to_separate_checks(self):
        self.assertTrue(application_scope({
            "apps/example/migrations/__init__.py", "apps/example/migrations/0002_new_field.py",
        }))
        self.assertFalse(application_scope({"apps/example/migrations/evil.sh"}))

    def test_go_schema_requires_exact_verified_manifest_paths(self):
        sql = "dataplane/production_new_table.sql"
        self.assertFalse(application_scope({sql}))
        self.assertTrue(application_scope({sql}, verified_go_paths={sql}))
        self.assertFalse(application_scope({"apps/example/views.py"}, verified_go_paths={sql}))
        self.assertFalse(application_scope({sql, "dataplane/production_other_table.sql"},
                                           verified_go_paths={sql}))

    def test_infrastructure_is_not_an_application_release(self):
        for path in ("Dockerfile", "dataplane/Dockerfile", "docker-compose.yml",
                     "deploy/production/hookstride-api-rollout.service",
                     ".github/workflows/ci.yml", "config/.env.production",
                     "dataplane/new_schema.sql", "scripts/ops/.env",
                     "../apps/example/views.py", "/apps/example/views.py",
                     "apps//example/views.py", "apps/example/evil\\file.py"):
            with self.subTest(path=path):
                self.assertFalse(application_scope({path}))

    def test_empty_and_malformed_diffs_are_refused(self):
        self.assertFalse(application_scope([]))
        self.assertFalse(application_scope([None]))


class RuntimeAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.host = Mock()
        self.host.lock.return_value = nullcontext()
        self.host.active.return_value = {"revision": "a" * 40, "slot": "old"}
        self.host.public_healthy.return_value = True
        self.candidate = {"status": "verified", "revision": "b" * 40}

    def test_routine_change_is_eligible_without_host_configuration(self):
        import production_full_stack_host as controller
        with (
            patch.object(controller, "ensure_runtime_proxy_bridge"),
            patch.object(controller, "discover_runtime_release", return_value=self.candidate),
            patch.object(controller, "changed_paths", return_value={
                "config/api_urls.py", "apps/example/views.py", "dataplane/internal/worker.go",
            }),
            patch.object(controller, "reviewed_testing_schedule", return_value=False),
            patch.object(controller, "without_reviewed_nonruntime_artifacts",
                         side_effect=lambda _g, _a, _b, paths: paths),
            patch.object(controller, "new_migration_files", return_value=set()) as migrations,
            patch.object(controller, "prepare_runtime") as prepare,
        ):
            self.assertEqual(controller.run_runtime(self.host, Mock()),
                             "eligible-for-runtime-staging")
            migrations.assert_called_once()
            prepare.assert_not_called()

    def test_unreviewed_go_sql_never_reaches_staging(self):
        import production_full_stack_host as controller
        with (
            patch.object(controller, "ensure_runtime_proxy_bridge"),
            patch.object(controller, "discover_runtime_release", return_value=self.candidate),
            patch.object(controller, "changed_paths",
                         return_value={"dataplane/production_new_table.sql"}),
            patch.object(controller, "_revision_tree", return_value={}),
            patch.object(controller.go_forward, "load_host_manifest", return_value=None),
            patch.object(controller, "reviewed_testing_schedule", return_value=False),
            patch.object(controller, "without_reviewed_nonruntime_artifacts",
                         side_effect=lambda _g, _a, _b, paths: paths),
            patch.object(controller, "new_migration_files") as migrations,
            patch.object(controller, "prepare_runtime") as prepare,
        ):
            with self.assertRaisesRegex(ValueError, "unrecognized infrastructure or schema"):
                controller.run_runtime(self.host, Mock(), apply_changes=True)
            migrations.assert_not_called()
            prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
