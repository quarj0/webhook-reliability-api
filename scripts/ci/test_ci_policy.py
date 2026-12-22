import ast
import json
import unittest
from pathlib import Path

from change_scope import validation_scope
from check_ci_policy import ROOT, validate
from ci_extra_scope import select


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(Path(__file__).with_name("ci_policy.json").read_text())
        self.workflows = {p.name: p.read_text() for p in (ROOT / ".github/workflows").glob("*.yml")}

    def test_helpers_support_system_python(self):
        for name in (
            "change_scope.py",
            "ci_extra_scope.py",
            "check_ci_policy.py",
            "test_ci_policy.py",
        ):
            path = Path(__file__).with_name(name)
            with self.subTest(file=name):
                ast.parse(path.read_text(), filename=str(path), feature_version=(3, 10))

    def test_real_workflows(self):
        self.assertEqual(validate(self.workflows, self.config), [])

    def test_release_intake_runs_full_validation_and_isolates_pr_audits(self):
        ref = "refs/heads/release/backend-intake-stability"
        self.assertEqual(
            validation_scope([("M", "docs/example.md")], ref, "push")[:3], (True, True, True)
        )
        audit = self.workflows["dependency-security-audit.yml"]
        self.assertIn("  pull_request:", audit)
        self.assertEqual(audit.count("    runs-on: ubuntu-24.04"), 2)
        self.assertEqual(audit.count('run: test "$RUNNER_ENVIRONMENT" = github-hosted'), 2)
        self.assertEqual(audit.count(ref), 2)
        self.assertIn(ref, self.workflows["ci.yml"])

    def test_pr_dependency_audit_host_isolation_cannot_be_removed(self):
        audit = self.workflows["dependency-security-audit.yml"]
        for old, new in (
            ("runs-on: ubuntu-24.04", "runs-on: self-hosted"),
            ('run: test "$RUNNER_ENVIRONMENT" = github-hosted', "run: true"),
            ("github.event_name == 'pull_request'", "false"),
            ("contents: read", "contents: write"),
        ):
            with self.subTest(marker=old):
                self.assertIn(old, audit)
                mutated = dict(self.workflows)
                mutated["dependency-security-audit.yml"] = audit.replace(old, new, 1)
                self.assertTrue(validate(mutated, self.config))

    def test_production_publication_remains_main_only(self):
        if not self.config["production"]:
            self.skipTest("Not the production workflow variant")
        for old, new in (
            ("    runs-on: ubuntu-24.04", "    runs-on: self-hosted"),
            ('run: test "$RUNNER_ENVIRONMENT" = github-hosted', "run: true"),
            ("github.ref == 'refs/heads/main'", "true"),
            ("github.event_name == 'push'", "true"),
            ("HOOKSTRIDE_PROD_IMAGE_TOKEN:", "UNSCOPED_TOKEN:"),
        ):
            with self.subTest(marker=old):
                changed = dict(self.workflows)
                prefix, lane = changed["ci.yml"].split("\n  docker:\n", 1)
                self.assertIn(old, lane)
                changed["ci.yml"] = prefix + "\n  docker:\n" + lane.replace(old, new, 1)
                self.assertTrue(validate(changed, self.config))
        changed = dict(self.workflows)
        changed["ci.yml"] = changed["ci.yml"].replace(
            "  docker-branch-rehearsal:\n    permissions:\n      contents: read",
            "  docker-branch-rehearsal:\n    permissions:\n      contents: read"
            "\n      packages: write",
        )
        self.assertTrue(validate(changed, self.config))

    def test_postgres_gate_cannot_silently_skip(self):
        self.assertIn(
            "refs/heads/release/backend-intake-stability",
            (ROOT / "scripts/ci/rootless-docker.sh").read_text(),
        )
        for marker in (", intake-postgres,", "needs.intake-postgres.result",
                       '"$INTAKE_RESULT" != success'):
            with self.subTest(marker=marker):
                changed = dict(self.workflows)
                self.assertEqual(changed["ci.yml"].count(marker), 2)
                changed["ci.yml"] = changed["ci.yml"].replace(marker, "")
                self.assertTrue(validate(changed, self.config))

    def test_duplicate_trigger_rejected(self):
        mutated = dict(self.workflows)
        mutated["frontend-ci.yml"] = mutated["frontend-ci.yml"].replace(
            "on:\n", "on:\n  push:\n", 1
        )
        self.assertTrue(validate(mutated, self.config))

    def test_sha_concurrency_rejected(self):
        mutated = dict(self.workflows)
        mutated["ci.yml"] = mutated["ci.yml"].replace("${{ github.ref }}", "${{ github.sha }}", 1)
        self.assertTrue(validate(mutated, self.config))

    def test_missing_route_rejected(self):
        mutated = dict(self.workflows)
        mutated["ci.yml"] = mutated["ci.yml"].replace(
            "needs.test.outputs.frontend_required == 'true'", "false", 1
        )
        self.assertTrue(validate(mutated, self.config))

    def test_package_scope(self):
        ref = "refs/heads/feature/package"
        for key, (prefix, _) in self.config["packages"].items():
            if key == "go_data_plane":
                continue
            changes = [("M", prefix + "example")]
            self.assertEqual(select(changes, ref, "push", self.config), {key})
            self.assertEqual(validation_scope(changes, ref, "push")[:3], (False, False, False))
            self.assertEqual(
                validation_scope(changes, "refs/heads/main", "push")[:3], (True, True, True)
            )
        self.assertEqual(select([("M", "docs/example.md")], ref, "push", self.config), set())
        self.assertEqual(select([], ref, "push", self.config), set(self.config["packages"]))
        self.assertEqual(
            select([("M", "scripts/ci/change_scope.py")], ref, "push", self.config),
            set(self.config["packages"]),
        )

    def test_support_and_frontend_do_not_select_independent_packages(self):
        for ref in ("refs/heads/main", "refs/heads/fix/support"):
            self.assertEqual(
                select([("M", "frontend/src/app/page.tsx")], ref, "push", self.config), set(),
            )
            self.assertEqual(
                select([("M", "apps/support/human.py")], ref, "push", self.config), set(),
            )
        self.assertEqual(
            select([("M", "sdk/python/client.py")], "refs/heads/main", "push", self.config),
            {"sdk_python"},
        )

    def test_go_scope(self):
        if "go_data_plane" not in self.config["packages"]:
            self.skipTest("No Go data plane on this branch")
        self.assertIn(
            "go_data_plane",
            select([("M", "dataplane/main.go")], "refs/heads/feature/go", "push", self.config),
        )
        self.assertIn(
            "go_data_plane",
            select([("M", "docs/example.md")], "refs/heads/backend-dev", "push", self.config),
        )

    def test_production_gate_rejected_when_missing(self):
        if not self.config["production"]:
            self.skipTest("Not the production workflow variant")
        mutated = dict(self.workflows)
        mutated["ci.yml"] = mutated["ci.yml"].replace(
            "Require successful release validation before building", "Build anyway"
        )
        self.assertTrue(validate(mutated, self.config))


if __name__ == "__main__":
    unittest.main()

