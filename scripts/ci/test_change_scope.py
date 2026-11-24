import unittest

from change_scope import classify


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


if __name__ == "__main__":
    unittest.main()
