import unittest
from unittest.mock import patch

from change_scope import changed_files, classify, validation_scope


class ScopeTests(unittest.TestCase):
    def test_main_and_manual_always_full(self):
        changes = [("M", "frontend/tests/e2e/smoke.spec.ts")]
        self.assertEqual(classify(changes, "refs/heads/main", "push"), (True, False, []))
        self.assertEqual(
            classify(changes, "refs/heads/feature", "workflow_dispatch"), (True, False, [])
        )

    def test_isolated_browser_specs(self):
        changes = [
            ("M", "frontend/tests/e2e/smoke.spec.ts"),
            ("A", "frontend/tests/e2e/new.spec.ts"),
        ]
        backend, partial, patterns = classify(changes, "refs/heads/feature", "push")
        self.assertFalse(backend)
        self.assertTrue(partial)
        self.assertEqual(len(patterns), 2)

    def test_shared_frontend_changes_require_full_browser_suite(self):
        for change in [
            ("D", "frontend/tests/e2e/old.spec.ts"),
            ("M", "frontend/src/app/page.tsx"),
            ("M", "frontend/tests/e2e/helpers.ts"),
            ("M", "frontend/pnpm-lock.yaml"),
        ]:
            with self.subTest(change=change):
                self.assertEqual(
                    classify([change], "refs/heads/feature", "push"), (False, False, [])
                )

    def test_mixed_unknown_and_empty_are_full(self):
        for changes in [
            [],
            [("M", "pyproject.toml")],
            [("M", "frontend/src/app/page.tsx"), ("M", "apps/webhooks/views.py")],
        ]:
            self.assertEqual(classify(changes, "refs/heads/feature", "push"), (True, False, []))

    def test_infrastructure_branches_always_full(self):
        self.assertEqual(
            classify(
                [("M", "frontend/src/app/page.tsx")], "refs/heads/ops/ci-optimization", "push"
            ),
            (True, False, []),
        )

    def test_consolidated_workflow_scope(self):
        cases = [
            ([("M", "docs/README.md")], (False, False, False)),
            ([("M", "tests/test_example.py")], (True, False, False)),
            ([("M", "apps/ingress/views.py")], (True, False, True)),
            ([("M", "frontend/src/app/page.tsx")], (False, True, True)),
            ([("M", "frontend/tests/e2e/smoke.spec.ts")], (False, True, False)),
            ([("D", "frontend/tests/e2e/old.spec.ts")], (False, True, True)),
            ([("M", "apps/webhooks/docs_catalog.json")], (True, True, True)),
            (
                [("M", "frontend/src/app/page.tsx"), ("M", "apps/ingress/views.py")],
                (True, True, True),
            ),
            ([("M", ".github/workflows/ci.yml")], (True, True, True)),
            ([("M", "go-data-plane/main.go")], (True, True, True)),
            ([], (True, True, True)),
        ]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                self.assertEqual(
                    validation_scope(changes, "refs/heads/feature/test", "push")[:3],
                    expected,
                )

    def test_development_release_and_manual_runs_keep_full_coverage(self):
        changes = [("M", "docs/README.md")]
        for branch in (
            "main", "backend-dev", "frontend-dev", "release/candidate",
            "ops/consolidate-ci-triggers", "feature/ops-console-resilience",
            "qa/customer-feature-integration",
        ):
            with self.subTest(branch=branch):
                self.assertEqual(
                    validation_scope(changes, f"refs/heads/{branch}", "push")[:3],
                    (True, True, True),
                )
        self.assertEqual(
            validation_scope(changes, "refs/heads/feature/test", "workflow_dispatch")[:3],
            (True, True, True),
        )

    def test_reverted_push_delta_is_not_lost(self):
        before = "1" * 40
        with (
            patch("change_scope.subprocess.check_output", return_value="base"),
            patch("change_scope.diff_paths", side_effect=[
                [("M", "docs/README.md")],
                [("M", "apps/ingress/views.py")],
            ]) as diff,
            patch("change_scope.Path.read_text", return_value='{"before":"' + before + '"}'),
            patch.dict("change_scope.os.environ", {"GITHUB_EVENT_NAME": "push"}),
        ):
            changes = changed_files()
        self.assertEqual(diff.call_count, 2)
        self.assertEqual(
            validation_scope(changes, "refs/heads/feature/test", "push")[:3],
            (True, False, True),
        )

    def test_missing_push_base_is_not_a_docs_only_success(self):
        with (
            patch("change_scope.subprocess.check_output", return_value="base"),
            patch("change_scope.diff_paths", return_value=[("M", "README.md")]),
            patch("change_scope.Path.read_text", return_value="{}"),
            patch.dict("change_scope.os.environ", {"GITHUB_EVENT_NAME": "push"}),
            self.assertRaises(ValueError),
        ):
            changed_files()


if __name__ == "__main__":
    unittest.main()
