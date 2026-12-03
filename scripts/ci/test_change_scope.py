import unittest

from change_scope import classify, required_jobs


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


    def test_unified_job_selection(self):
        cases = [
            ([("M", "docs/README.md")], (False, False, False)),
            ([("M", "apps/ingress/views.py")], (True, False, True)),
            ([("M", "frontend/src/app/page.tsx")], (False, True, True)),
            ([("M", "frontend/tests/e2e/smoke.spec.ts")], (False, True, False)),
            ([("D", "frontend/tests/e2e/smoke.spec.ts")], (False, True, True)),
            ([("M", "apps/webhooks/docs_catalog.json")], (True, True, True)),
            ([("M", ".github/workflows/ci.yml")], (True, True, True)),
            ([("M", "unknown.txt")], (True, True, True)),
            ([("M", "apps/ingress/views.py"), ("M", "frontend/src/app/page.tsx")], (True, True, True)),
            ([], (True, True, True)),
        ]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                self.assertEqual(required_jobs(changes, "refs/heads/feature/example", "push"), expected)

    def test_release_and_development_branches_are_not_scoped(self):
        changes = [("M", "docs/README.md")]
        for branch in ("main", "backend-dev", "frontend-dev", "release/example", "qa/example",
                       "feature/ops-console-resilience", "fix/production-redis-dns"):
            with self.subTest(branch=branch):
                self.assertEqual(required_jobs(changes, f"refs/heads/{branch}", "push"), (True, True, True))
        self.assertEqual(required_jobs(changes, "refs/heads/example", "workflow_dispatch"), (True, True, True))


if __name__ == "__main__":
    unittest.main()
