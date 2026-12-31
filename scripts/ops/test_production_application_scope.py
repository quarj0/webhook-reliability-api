"""Regression tests for portable application release scope."""
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from production_application_scope import application_scope


class ApplicationScopeTests(unittest.TestCase):
    def test_routine_feature_and_settings_need_no_host_allowlist(self):
        paths = {"apps/new_feature/views.py", "config/settings.py",
                 "dataplane/internal/delivery/authority.go",
                 "dataplane/dashboard_observability_v3_draft.sql",
                 "scripts/ops/production_full_stack_host.py", "docs/new-guide.md",
                 "frontend/src/page.tsx", "uv.lock",
                 ".github/workflows/main-dashboard-compatibility-postgres.yml"}
        self.assertTrue(application_scope(paths))

    def test_inert_review_files_do_not_need_blob_pins(self):
        self.assertTrue(application_scope({
            "dataplane/dashboard_revision_counters_draft.sql",
            "ops/reliability/cloudflare/package.json",
            "ops/reliability/cloudflare/package-lock.json",
        }))

    def test_django_migrations_remain_subject_to_separate_checks(self):
        self.assertTrue(application_scope({
            "apps/example/migrations/__init__.py",
            "apps/example/migrations/0002_new_field.py",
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
                     "apps//example/views.py", "apps/example/evil\\\\file.py"):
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
                "config/settings.py", "apps/example/views.py",
                "dataplane/dashboard_revision_counters_draft.sql",
            }),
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
            patch.object(controller, "new_migration_files") as migrations,
            patch.object(controller, "prepare_runtime") as prepare,
        ):
            with self.assertRaisesRegex(ValueError, "unrecognized infrastructure or schema"):
                controller.run_runtime(self.host, Mock(), apply_changes=True)
            migrations.assert_not_called()
            prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
