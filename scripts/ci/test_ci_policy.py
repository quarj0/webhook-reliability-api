import ast
import json
import unittest
from pathlib import Path

from change_scope import validation_scope
from check_ci_policy import BACKEND_PUSH_SCOPE, ROOT, validate
from ci_extra_scope import select


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(Path(__file__).with_name("ci_policy.json").read_text())
        self.workflows = {
            p.name: p.read_text() for p in (ROOT / ".github/workflows").glob("*.y*ml")
        }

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

    def test_capacity_waits_for_browser_jobs_without_requiring_them_to_pass(self):
        for before, after in (
            ("needs: [test, frontend, cross-stack]", "needs: test"),
            ("!cancelled() && needs.test.result == 'success' &&", "success() &&"),
        ):
            with self.subTest(before=before):
                mutated = dict(self.workflows)
                self.assertIn(before, mutated["ci.yml"])
                mutated["ci.yml"] = mutated["ci.yml"].replace(before, after)
                self.assertTrue(validate(mutated, self.config))

    def test_persistent_ci_runner_rejected(self):
        mutated = dict(self.workflows)
        mutated["frontend-ci.yml"] = mutated["frontend-ci.yml"].replace(
            "runs-on: ubuntu-24.04", "runs-on: [self-hosted, Linux, X64]"
        )
        self.assertTrue(validate(mutated, self.config))

    def test_new_and_noncanonical_validation_cannot_use_persistent_runners(self):
        for file in ("extra.yaml", "backend-dev-ci.yml", "check-production-domain.yml"):
            for target in ("self-hosted", "[self-hosted, Linux]", "\n      - self-hosted"):
                with self.subTest(file=file, target=target):
                    changed = dict(self.workflows)
                    changed[file] = changed.get(file, "jobs:") + (
                        f"\n  added-validation:\n    runs-on: {target}\n"
                    )
                    self.assertTrue(validate(changed, self.config))

    def test_no_persistent_runner_exceptions(self):
        for file, job in (
            ("backend-dev-ci.yml", "deploy-staging"),
            ("coolify.yml", "deploy"),
            ("contabo-builder-preflight.yml", "inspect"),
            ("contabo-runner-smoke.yml", "verify"),
            ("publish-hookstride-cli.yml", "build"),
            ("publish-hookstride-cli.yml", "publish"),
        ):
            with self.subTest(file=file, job=job):
                changed = dict(self.workflows)
                changed[file] = f"jobs:\n  {job}:\n    runs-on: self-hosted\n"
                self.assertIn(
                    f"{file}/{job} requires a disposable hosted runner",
                    validate(changed, self.config),
                )

    def test_production_candidate_checks_do_not_deploy(self):
        steps = self.workflows["coolify.yml"].split("  deploy:\n", 1)[1]
        self.assertIn("No deployment performed", steps)
        self.assertIn("steps.verify.outputs.deploy == 'true'", steps)
        self.assertNotIn("secrets.", steps)
        self.assertNotIn("deploy-coolify", steps)

    def test_django_staging_deployment_is_hosted_and_exact_commit_gated(self):
        job = self.workflows["backend-dev-ci.yml"].split("  deploy-staging:\n", 1)[1]
        for marker in (
            "runs-on: ubuntu-24.04",
            "environment: staging",
            "github.event_name == 'push'",
            "github.ref == 'refs/heads/backend-dev'",
            "github.repository == 'quarj0/webhook-reliability-api'",
            "vars.HOOKSTRIDE_STAGING_CUTOVER_REHEARSAL != 'true'",
            "needs: [api, docker, classify-staging-push, organization-postgres]",
            "needs.classify-staging-push.outputs.kind == 'runtime'",
            "classify-staging-deploy.py approve-candidate",
            "head_sha=$GITHUB_SHA",
            "classify-staging-deploy.py ci-result",
            'if [[ "$conclusion" != success ]]',
            "steps.verify.outputs.deploy == 'true' && env.STAGING_DJANGO_AUTO_DEPLOY == 'true'",
            "run: bash scripts/ci/deploy-coolify-staging.sh django",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, job)
        self.assertEqual(job.count("secrets."), 1)
        self.assertIn("secrets.COOLIFY_STAGING_TOKEN", job)
        self.assertNotIn("deploy-coolify-staging.sh go", job)
        self.assertNotIn("self-hosted", job)

    def test_hosted_preflight_runs_before_checkout_from_workspace(self):
        for name in ("check-production-domain", "kubernetes-scaffold-ci",
                     "live-dev-smoke", "nextjs-staging-backend-ci"):
            before = self.workflows[name + ".yml"].split("uses: actions/checkout")[0]
            self.assertIn("runs-on: ubuntu-24.04", before)
            self.assertIn("working-directory: ${{ github.workspace }}", before)
            self.assertIn('test "$RUNNER_ENVIRONMENT" = github-hosted', before)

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

    def test_backend_push_candidate_isolation_is_required_for_called_workflows(self):
        self.assertTrue(self.config["preserve_backend_dev_push_candidates"])
        names = ["ci.yml", "frontend-ci.yml", "integration-ci.yml"]
        names.extend(file for _, file in self.config["packages"].values())
        for name in names:
            with self.subTest(workflow=name):
                mutated = dict(self.workflows)
                self.assertIn(BACKEND_PUSH_SCOPE, mutated[name])
                mutated[name] = mutated[name].replace(BACKEND_PUSH_SCOPE, "", 1)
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

    def test_native_sdk_helpers_require_package_checks(self):
        expected = {key for key in self.config["packages"] if key.startswith("sdk_")}
        for path in (
            "scripts/ci/sdk-native-container.sh",
            "scripts/ci/sdk-native-contracts.sh",
            "scripts/ci/rootless-docker.sh",
        ):
            with self.subTest(path=path):
                extra = {"go_data_plane"} if (
                    path.endswith("rootless-docker.sh")
                    and "go_data_plane" in self.config["packages"]
                ) else set()
                self.assertEqual(
                    select([("M", path)], "refs/heads/feature/package", "push", self.config),
                    expected | extra,
                )

    def test_go_scope(self):
        if "go_data_plane" not in self.config["packages"]:
            self.skipTest("No Go data plane on this branch")
        self.assertIn(
            "go_data_plane",
            select([("M", "dataplane/main.go")], "refs/heads/feature/go", "push", self.config),
        )
        for path in ("scripts/ci/rootless-docker.sh", "scripts/ci/go-reliability-fixture.sh"):
            self.assertIn(
                "go_data_plane",
                select([("M", path)], "refs/heads/feature/go", "push", self.config),
            )
        self.assertIn(
            "go_data_plane",
            select([("M", "docs/example.md")], "refs/heads/backend-dev", "push", self.config),
        )

    def test_production_dependency_audit_gate_rejected_when_missing(self):
        for workflow, before, after, message in (
            ("ci.yml", "Require successful release validation before building",
             "Build anyway", "Production fail-closed gate missing"),
            ("ci.yml", "[test, frontend, cross-stack, dependency-audit]",
             "[test, frontend, cross-stack]",
             "Production image build must depend on the dependency audit"),
            ("dependency-security-audit.yml", "  pull_request:\n", "  push:\n",
             "Pre-merge and reusable dependency audit triggers are required"),
            ("dependency-security-audit.yml", "  workflow_call:\n", "",
             "Pre-merge and reusable dependency audit triggers are required"),
        ):
            with self.subTest(before=before):
                changed = dict(self.workflows)
                self.assertIn(before, changed[workflow])
                changed[workflow] = changed[workflow].replace(before, after)
                self.assertIn(message, validate(changed, self.config))


if __name__ == "__main__":
    unittest.main()
