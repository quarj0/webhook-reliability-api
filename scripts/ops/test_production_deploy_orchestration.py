import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from production_deploy_orchestration import changed_paths, run_once

OLD, NEW = "a" * 40, "b" * 40
ACTIVE = {"revision": OLD, "slot": "hookstride-prod-private-candidate-aaaaaaa"}
CANDIDATE = {"status": "verified", "revision": NEW, "run_id": 1, "run_attempt": 1,
             "image": "ghcr.io/quarj0/hookstride-production-django@sha256:" + "c" * 64}
MAIN = {"ref": "refs/heads/main", "object": {"type": "commit", "sha": NEW}}


def file(path, status="modified", **extra):
    return dict(filename=path, status=status, **extra)


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.github = Mock()
        self.host = Mock()
        self.host.lock.return_value = nullcontext()
        self.host.active.return_value = ACTIVE
        self.host.public_healthy.return_value = True
        self.host.compatible.return_value = True
        self.discover = Mock(return_value=CANDIDATE)
        self.files(file("config/urls.py"))

    def files(self, *modified, **extra):
        self.github.metadata.side_effect = [
            dict(dict(status="ahead", behind_by=0, base_commit={"sha": OLD},
                      merge_base_commit={"sha": OLD}, files=list(modified)), **extra),
            MAIN,
        ]

    def run_release(self, apply=False):
        return run_once(self.host, self.github, self.discover, apply=apply).status

    def test_shadow_never_starts_a_candidate(self):
        self.assertEqual(self.run_release(), "eligible-for-private-staging")
        self.host.stage_private.assert_not_called()
        self.host.switch.assert_not_called()

    def test_verified_compatible_web_only_switch(self):
        self.assertEqual(self.run_release(apply=True), "switched")
        self.host.switch.assert_called_once_with(
            ACTIVE, CANDIDATE, "hookstride-prod-private-candidate-bbbbbbb")

    def test_frontend_and_other_components_do_not_switch_api(self):
        for path, outcome in [("frontend/app/page.tsx", "frontend-only"),
                              ("config/settings.py", "full-stack-review"),
                              ("go/cmd/main.go", "full-stack-review"),
                              ("apps/alerts/migrations/0004.py", "full-stack-review")]:
            self.files(file(path))
            self.assertEqual(self.run_release(apply=True), outcome)
        self.host.stage_private.assert_not_called()

    def test_metadata_and_codeql_changes_do_not_trigger_runtime_rollout(self):
        self.files(file("README.md"), file(".github/workflows/codeql.yml"),
                   file("frontend/package.json"), file("frontend/pnpm-lock.yaml"))
        self.assertEqual(self.run_release(apply=True), "no-api-change")
        self.host.stage_private.assert_not_called()
        self.host.switch.assert_not_called()

    def test_nonruntime_exemptions_do_not_hide_runtime_or_unknown_changes(self):
        for path in ("dataplane/main.go", "apps/alerts/migrations/0004.py",
                     ".github/workflows/ci.yml", "Dockerfile", "pyproject.toml"):
            self.files(file("README.md"), file(".github/workflows/codeql.yml"), file(path))
            self.assertEqual(self.run_release(apply=True), "full-stack-review")
        self.files(file("README.md", "renamed", previous_filename="apps/alerts/tasks.py"))
        self.assertEqual(self.run_release(apply=True), "full-stack-review")
        self.host.stage_private.assert_not_called()
        self.host.switch.assert_not_called()

    def test_renames_are_classified_from_both_sides(self):
        self.files(file("config/urls.py", "renamed", previous_filename="config/settings.py"))
        self.assertEqual(self.run_release(apply=True), "full-stack-review")
        self.host.stage_private.assert_not_called()

    def test_unknown_ancestry_and_truncation_refuse(self):
        self.files(file("config/urls.py"), behind_by=2)
        with self.assertRaises(ValueError):
            self.run_release()
        self.files(*(file(f"frontend/{i}") for i in range(300)))
        with self.assertRaises(ValueError):
            self.run_release()

    def test_large_diff_uses_complete_trees_including_hidden_backend_change(self):
        old_tree, new_tree = "c" * 40, "d" * 40
        old_entries = [
            dict(path=f"frontend/{i}", type="blob", mode="100644", sha="e" * 40)
            for i in range(300)
        ]
        old_entries.append(dict(path="apps/old.py", type="blob", mode="100644", sha=OLD))
        new_entries = [dict(item, sha=NEW) for item in old_entries[:-1]]
        new_entries.append(dict(path="dataplane/main.go", type="blob", mode="100755", sha=OLD))
        comparison = dict(status="ahead", behind_by=0, base_commit={"sha": OLD},
                          merge_base_commit={"sha": OLD},
                          files=[file(f"frontend/{i}") for i in range(300)])
        self.github.metadata.side_effect = [
            comparison,
            {"sha": OLD, "tree": {"sha": old_tree}},
            {"sha": old_tree, "truncated": False, "tree": old_entries},
            {"sha": NEW, "tree": {"sha": new_tree}},
            {"sha": new_tree, "truncated": False, "tree": new_entries},
        ]
        paths = changed_paths(self.github, OLD, NEW)
        self.assertEqual(len(paths), 302)
        self.assertIn("apps/old.py", paths)
        self.assertIn("dataplane/main.go", paths)

    def test_large_diff_refuses_truncated_tree(self):
        self.github.metadata.side_effect = [
            dict(status="ahead", behind_by=0, base_commit={"sha": OLD},
                 merge_base_commit={"sha": OLD}, files=[]),
            {"sha": OLD, "tree": {"sha": "c" * 40}},
            {"sha": "c" * 40, "truncated": True, "tree": []},
        ]
        with self.assertRaisesRegex(ValueError, "Incomplete immutable release tree"):
            changed_paths(self.github, OLD, NEW)

    def test_unhealthy_baseline_refuses_before_discovery(self):
        self.host.public_healthy.return_value = False
        with self.assertRaises(RuntimeError):
            self.run_release(apply=True)
        self.discover.assert_not_called()

    def test_compatibility_hold_does_not_switch(self):
        self.host.compatible.return_value = False
        self.assertEqual(self.run_release(apply=True), "candidate-not-compatible")
        self.host.stage_private.assert_called_once()
        self.host.switch.assert_not_called()

    def test_main_rerun_after_staging_refuses_switch(self):
        self.discover.side_effect = [CANDIDATE, CANDIDATE, dict(CANDIDATE, run_attempt=2)]
        self.assertEqual(self.run_release(apply=True), "release-changed")
        self.host.switch.assert_not_called()

    def test_interrupted_journal_must_be_resolved_first(self):
        self.host.reconcile.side_effect = RuntimeError("unresolved")
        with self.assertRaises(RuntimeError):
            self.run_release(apply=True)
        self.host.active.assert_not_called()

    def test_controller_scripts_do_not_permanently_block_the_next_web_release(self):
        self.files(file("config/urls.py"), file("scripts/ops/production_route_transaction.py"))
        self.assertEqual(self.run_release(), "eligible-for-private-staging")
        self.host.reconcile.assert_called_once_with(apply=False)


    def test_same_controller_accepts_two_successive_releases_without_reconfiguration(self):
        final = "f" * 40
        current = dict(ACTIVE)
        self.host.active.side_effect = lambda: dict(current)

        def switch(active, candidate, slot):
            self.assertEqual(active, current)
            current.update(revision=candidate["revision"], slot=slot)

        self.host.switch.side_effect = switch
        for revision in (NEW, final):
            before = current["revision"]
            self.discover.return_value = dict(CANDIDATE, revision=revision)
            self.github.metadata.side_effect = [
                {
                    "status": "ahead", "behind_by": 0,
                    "base_commit": {"sha": before}, "merge_base_commit": {"sha": before},
                    "files": [file("config/urls.py")],
                },
                {"ref": "refs/heads/main", "object": {"type": "commit", "sha": revision}},
            ]
            result = run_once(self.host, self.github, self.discover, apply=True)
            self.assertEqual(result, ("switched", revision))
        self.assertEqual(current["revision"], final)
        self.assertEqual(self.host.switch.call_count, 2)
        self.assertEqual(self.host.lock.call_count, 2)
