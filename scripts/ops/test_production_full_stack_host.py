"""Policy checks for explicit full-stack scope and unsafe change refusal."""
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from production_full_stack_host import (
    RuntimeFullStackHost,
    RuntimeProductionHost,
    current_host,
    new_migration_files,
    run_runtime,
    supported_paths,
    supported_runtime_paths,
)
from production_route_transaction import encode, encode_runtime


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


    def test_expansion_policy_does_not_accept_historical_edits(self):
        path = "apps/controlplane/migrations/9999_fixture.py"
        self.assertTrue(supported_paths({path}, allow_expansion=True))
        self.assertFalse(supported_paths({path, "config/settings.py"}, allow_expansion=True))
        item = ("blob", "100644", "a" * 40)
        with patch("production_full_stack_host._revision_tree", side_effect=[{}, {path: item}]):
            self.assertEqual(
                new_migration_files(None, "a", "b", {path}), {("controlplane", "9999_fixture")},
            )
        for trees in (
            [{path: item}, {path: item}],
            [{path: item}, {}],
            [{}, {path: ("blob", "120000", "a" * 40)}],
        ):
            with (
                patch("production_full_stack_host._revision_tree", side_effect=trees),
                self.assertRaises(ValueError),
            ):
                new_migration_files(None, "a", "b", {path})


class RuntimeAdapterTests(unittest.TestCase):
    def setUp(self):
        # Exercise the bound coordinator interface without creating containers.
        self.host = RuntimeFullStackHost.__new__(RuntimeFullStackHost)
        self.plan = {
            "old": {"go-worker": "old", "worker": "old-django", "go-api": "old-api"},
            "new": {"go-worker": "new", "worker": "new-django", "go-api": "new-api"},
        }
        self.host.plan = self.plan
        self.host.worker = Mock()
        self.host.ingress = Mock()
        self.host.retained = Mock()

    def test_go_worker_dispatches_to_exact_pair_adapter(self):
        self.host.ensure_stopped("go-worker", "old")
        self.host.ensure_running("go-worker", "new", "old")
        self.host.worker.ensure_stopped.assert_called_once_with(self.plan, "old")
        self.host.worker.ensure_running.assert_called_once_with(self.plan, "new", "old")

    def test_ingress_requires_route_aware_lifecycle(self):
        with self.assertRaisesRegex(ValueError, "route verification"):
            self.host.ensure_stopped("go-api", "old-api")
        with self.assertRaisesRegex(ValueError, "parallel readiness"):
            self.host.ensure_running("go-api", "new-api", "old-api")
        self.host.retire_previous_ingress(self.plan)
        self.host.ingress.retire_previous_ingress.assert_called_once_with(self.plan)

    def test_django_background_bridge_is_bound_to_exact_generation(self):
        self.plan.update(old_revision="a" * 40, revision="b" * 40)
        self.host.private_network = "private"
        self.host.engine = Mock()
        old = {
            "Id": "old-django",
            "Config": {"Labels": {"org.opencontainers.image.revision": "a" * 40}, "Env": []},
            "NetworkSettings": {"Networks": {}},
        }
        self.assertEqual(self.host._background_bridge("worker", old), set())
        with self.assertRaises(ValueError):
            self.host._background_bridge("worker", {**old, "Id": "third"})
        with self.assertRaises(ValueError):
            self.host._background_bridge("worker", {**old, "Id": "new-django"})

    def test_runtime_adapter_refuses_unknown_plan_and_identity(self):
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.host.start_candidate_ingress({})
        with self.assertRaisesRegex(ValueError, "Unknown runtime"):
            self.host.ensure_stopped("go-worker", "third")
        self.host.worker.ensure_stopped.assert_not_called()
        self.host.ingress.start_candidate_ingress.assert_not_called()


class RuntimeEntryTests(unittest.TestCase):
    def test_route_format_selects_controller_and_unknown_route_is_refused(self):
        slot = "hookstride-prod-private-candidate-aaaaaaa"
        with patch("production_full_stack_host._read_route", return_value=(encode(slot), None)):
            self.assertNotIsInstance(current_host(), RuntimeProductionHost)
        with patch("production_full_stack_host._read_route",
                   return_value=(encode_runtime(slot), None)):
            self.assertIsInstance(current_host(), RuntimeProductionHost)
        with (
            patch("production_full_stack_host._read_route", return_value=(b"{}", None)),
            self.assertRaises(ValueError),
        ):
            current_host()

    def test_go_application_changes_are_eligible_but_not_authority_or_sql(self):
        self.assertTrue(supported_runtime_paths({"dataplane/delivery.go"}))
        self.assertTrue(supported_runtime_paths({"dataplane/main.go", "apps/webhooks/views.py"}))
        for path in ("dataplane/schema.sql", "dataplane/authority.go", "dataplane/Dockerfile",
                     "deploy/egress/squid.conf", "config/settings.py"):
            self.assertFalse(supported_runtime_paths({path}))

    def test_shadow_runtime_never_prepares_or_applies(self):
        host = Mock()
        host.lock.return_value = nullcontext()
        host.active.return_value = {"revision": "a" * 40, "slot": "old"}
        host.public_healthy.return_value = True
        candidate = {"status": "verified", "revision": "b" * 40}
        with (
            patch("production_full_stack_host.discover_runtime_release", return_value=candidate),
            patch("production_full_stack_host.changed_paths", return_value={"dataplane/main.go"}),
            patch("production_full_stack_host.prepare_runtime") as prepare,
        ):
            self.assertEqual(run_runtime(host, None), "eligible-for-runtime-staging")
        prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
