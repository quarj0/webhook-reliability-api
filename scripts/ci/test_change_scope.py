import json
import unittest
from pathlib import Path
from unittest.mock import patch

from change_scope import (
    changed_files,
    classify,
    feature_diff_base,
    validation_scope,
    verified_ci_base,
)
from ci_extra_scope import select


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
            "main", "backend-dev", "release/candidate",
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

    def test_feature_scope_uses_nearest_verified_integration_checkpoint(self):
        with (
            patch("change_scope.merge_bases", side_effect=[["main"], ["backend"], ["main"]]),
            patch("change_scope.subprocess.run") as exists,
            patch("change_scope.verified_ci_base", side_effect=[
                "main-green", "backend-green", ValueError("no checkpoint"),
            ]) as verified,
            patch("change_scope.subprocess.check_output", return_value="backend-green\n") as unique,
        ):
            exists.return_value.returncode = 0
            self.assertEqual(feature_diff_base("refs/heads/fix/ops-ticket"), "backend-green")
            verified.assert_any_call("refs/heads/backend-dev", "backend")
            unique.assert_called_once_with(
                ["git", "merge-base", "--independent", "main-green", "backend-green"], text=True
            )

    def test_unvalidated_integration_changes_remain_in_feature_scope(self):
        with (
            patch("change_scope.merge_bases", side_effect=[["main"], ["backend"], ["frontend"]]),
            patch("change_scope.subprocess.run") as exists,
            patch("change_scope.verified_ci_base", side_effect=[
                "main-green", ValueError("pending"), ValueError("failed"),
            ]),
            patch("change_scope.subprocess.check_output", return_value="main-green\n"),
        ):
            exists.return_value.returncode = 0
            self.assertEqual(feature_diff_base("refs/heads/fix/docs"), "main-green")

    def test_incomparable_or_missing_integration_ancestors_fall_back(self):
        with (
            patch("change_scope.merge_bases", side_effect=[["main"], ["backend"], ["frontend"]]),
            patch("change_scope.subprocess.run") as exists,
            patch("change_scope.verified_ci_base", side_effect=["main", "backend", "frontend"]),
            patch("change_scope.subprocess.check_output", return_value="backend\nfrontend\n"),
        ):
            exists.return_value.returncode = 0
            self.assertEqual(feature_diff_base("refs/heads/fix/mixed"), "main")
        with (
            patch("change_scope.merge_bases", return_value=["main"]),
            patch("change_scope.subprocess.run") as exists,
            patch("change_scope.verified_ci_base", return_value="main"),
            patch("change_scope.subprocess.check_output", return_value="main\n"),
        ):
            exists.return_value.returncode = 1
            self.assertEqual(feature_diff_base("refs/heads/fix/missing"), "main")

    def test_no_verified_feature_checkpoint_requires_full_validation(self):
        with (
            patch("change_scope.merge_bases", return_value=["ancestor"]),
            patch("change_scope.subprocess.run") as exists,
            patch("change_scope.verified_ci_base", side_effect=ValueError("no successful CI")),
            self.assertRaises(ValueError),
        ):
            exists.return_value.returncode = 0
            feature_diff_base("refs/heads/fix/docs")

    def test_release_baseline_is_not_narrowed(self):
        for ref in ("main", "backend-dev", "frontend-dev", "release/candidate", "ops/deploy"):
            with (
                self.subTest(ref=ref),
                patch("change_scope.merge_bases", return_value=["main"]) as base,
                patch("change_scope.verified_ci_base", return_value="main-green") as verified,
            ):
                self.assertEqual(feature_diff_base("refs/heads/" + ref), "main-green")
                base.assert_called_once_with("refs/remotes/origin/main")
                verified.assert_called_once_with("refs/heads/main", "main")

    def test_feature_delta_keeps_cumulative_changes_and_reverts(self):
        with (
            patch("change_scope.feature_diff_base", return_value="dev-base"),
            patch("change_scope.diff_paths", side_effect=[
                [("M", "apps/support/human.py")],
                [("M", "ops/operator/public/desk.mjs")],
            ]) as diff,
            patch("change_scope.Path.read_text", return_value='{"before":"' + "1" * 40 + '"}'),
            patch.dict("change_scope.os.environ", {
                "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/fix/ops-ticket",
            }),
        ):
            self.assertEqual(changed_files(), [
                ("M", "apps/support/human.py"), ("M", "ops/operator/public/desk.mjs"),
            ])
            self.assertEqual(diff.call_args_list[0].args, ("dev-base",))

    def test_frontend_dev_uses_component_scope(self):
        ref = "refs/heads/frontend-dev"
        self.assertEqual(
            validation_scope([("M", "frontend/src/app/page.tsx")], ref, "push")[:3],
            (False, True, True),
        )
        self.assertEqual(
            validation_scope([("M", "docs/example.md")], ref, "push")[:3],
            (False, False, False),
        )

    def test_independent_cli_does_not_expand_frontend_core_scope(self):
        changes = [("M", "cli/src/client.py"), ("M", "frontend/src/app/page.tsx")]
        self.assertEqual(
            validation_scope(changes, "refs/heads/fix/mixed", "push")[:3],
            (False, True, True),
        )

    def test_cli_is_independently_routed(self):
        config = json.loads(Path(__file__).with_name("ci_policy.json").read_text())
        ref = "refs/heads/frontend-dev"
        self.assertEqual(select([("M", "frontend/src/app/page.tsx")], ref, "push", config), set())
        self.assertEqual(select([("M", "cli/src/client.py")], ref, "push", config), {"cli"})
        self.assertEqual(
            validation_scope([("M", "cli/src/client.py")], ref, "push")[:3],
            (False, False, False),
        )
        root = Path(__file__).resolve().parents[2]
        primary = (root / ".github/workflows/ci.yml").read_text()
        standalone = (root / ".github/workflows/hookstride-cli-ci.yml").read_text()
        self.assertIn("needs.test.outputs.cli_required == 'true'", primary)
        self.assertIn("workflow_call:", standalone)
        self.assertNotIn("  push:", standalone)

    def test_checkpoint_requires_success_same_branch_ancestry_and_policy(self):
        before, valid, newer, legacy, other = ("1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40)

        def run(sha, number, **extra):
            return {
                "head_sha": sha, "head_branch": "backend-dev", "event": "push",
                "status": "completed", "conclusion": "success",
                "run_number": number, "run_attempt": 1, **extra,
            }

        with (
            patch("change_scope.canonical_push_runs", return_value=[
                run(other, 50, head_branch="main"),
                run(other, 40, conclusion="failure"),
                run(other, 35),
                run(newer, 30),
                run(legacy, 20),
                run(valid, 10),
            ]),
            patch("change_scope.ancestor_of", side_effect=lambda a, b: a != newer),
            patch(
                "change_scope.checkpoint_policy_matches",
                side_effect=lambda sha: sha in {valid, other},
            ),
        ):
            self.assertEqual(verified_ci_base("refs/heads/backend-dev", before), valid)

    def test_no_checkpoint_and_force_push_fail_to_full_validation(self):
        with (
            patch("change_scope.canonical_push_runs", return_value=[]),
            patch("change_scope.ancestor_of", return_value=True),
            self.assertRaises(ValueError),
        ):
            verified_ci_base("refs/heads/main", "1" * 40)
        with (
            patch("change_scope.ancestor_of", return_value=False),
            self.assertRaises(ValueError),
        ):
            verified_ci_base("refs/heads/main", "1" * 40)

    def test_permanent_branch_carries_unvalidated_delta_and_revert(self):
        before = "1" * 40
        with (
            patch("change_scope.verified_ci_base", return_value="last-green") as checkpoint,
            patch("change_scope.diff_paths", side_effect=[
                [("M", "sdk/python/client.py")],
                [("M", "frontend/src/app/page.tsx")],
            ]),
            patch("change_scope.Path.read_text", return_value='{"before":"' + before + '"}'),
            patch.dict("change_scope.os.environ", {
                "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main",
            }),
        ):
            self.assertEqual(changed_files(), [
                ("M", "sdk/python/client.py"), ("M", "frontend/src/app/page.tsx"),
            ])
            checkpoint.assert_called_once_with("refs/heads/main", before)

    def test_reverted_push_delta_is_not_lost(self):
        before = "1" * 40
        with (
            patch("change_scope.feature_diff_base", return_value="base"),
            patch("change_scope.diff_paths", side_effect=[
                [("M", "docs/README.md")],
                [("M", "apps/ingress/views.py")],
            ]) as diff,
            patch("change_scope.Path.read_text", return_value='{"before":"' + before + '"}'),
            patch.dict("change_scope.os.environ", {
                "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/fix/test",
            }),
        ):
            changes = changed_files()
        self.assertEqual(diff.call_count, 2)
        self.assertEqual(
            validation_scope(changes, "refs/heads/feature/test", "push")[:3],
            (True, False, True),
        )

    def test_missing_push_base_is_not_a_docs_only_success(self):
        with (
            patch("change_scope.feature_diff_base", return_value="base"),
            patch("change_scope.diff_paths", return_value=[("M", "README.md")]),
            patch("change_scope.Path.read_text", return_value="{}"),
            patch.dict("change_scope.os.environ", {
                "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/fix/test",
            }),
            self.assertRaises(ValueError),
        ):
            changed_files()


if __name__ == "__main__":
    unittest.main()
