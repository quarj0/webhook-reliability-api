"""Policy checks for explicit full-stack scope and unsafe change refusal."""
import base64
import hashlib
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from production_full_stack_docker import MANAGED
from production_full_stack_host import (
    CURRENT_RETAINED_DJANGO_GATEWAY,
    INDEPENDENT_MONITOR_DEPENDENCY_TRANSITION,
    LEGACY_RETAINED_DJANGO_GATEWAY,
    OFFLINE_OBSERVATION_BLOBS,
    SETTINGS_PATH,
    TESTING_SCHEDULE_ADDITION,
    TESTING_SCHEDULE_ANCHOR,
    TESTING_SCHEDULE_NEW,
    TESTING_SCHEDULE_OLD,
    TESTING_SCHEDULE_TASKS,
    RuntimeFullStackHost,
    RuntimeProductionHost,
    _settings_schedule_delta,
    cleanup_retired_runtime,
    current_host,
    new_migration_files,
    retained_django_gateway_compatible,
    reviewed_testing_schedule,
    run_runtime,
    superseded_runtime_plan,
    supported_paths,
    supported_runtime_paths,
    without_reviewed_nonruntime_artifacts,
)
from production_full_stack_transaction import RETAINED_ROLES, RUNTIME_ROLES, Journal
from production_route_transaction import encode, encode_runtime


class RetainedLegacyGatewayTests(unittest.TestCase):
    def test_exact_retained_only_exception_and_strict_default(self):
        old = LEGACY_RETAINED_DJANGO_GATEWAY + b"\n"
        new = CURRENT_RETAINED_DJANGO_GATEWAY + b"\n"
        self.assertTrue(retained_django_gateway_compatible(new, new))
        self.assertFalse(retained_django_gateway_compatible(old, new))
        self.assertTrue(retained_django_gateway_compatible(old, new, legacy_peer=new))
        for gateway, application, peer in (
            (b"unknown", new, new), (old, b"unknown", new),
            (old, new, b"unknown"), (old, new, old),
            (old.replace(b"180006", b"180007"), new, new),
            (old, new.replace(b"3.3.5", b"3.3.6"), new),
        ):
            self.assertFalse(retained_django_gateway_compatible(
                gateway, application, legacy_peer=peer,
            ))

    def test_retired_peer_requires_exact_serving_and_journal_authority(self):
        adapter = RuntimeFullStackHost.__new__(RuntimeFullStackHost)
        plan = {"old_slot": "old", "new_slot": "new", "old_revision": "a" * 40,
                "revision": "b" * 40, "api_ids": {"old": "1" * 64, "new": "2" * 64}}
        adapter.plan = plan
        adapter.host = Mock()
        states = {"old": True, "new": True}
        adapter._api_identity = lambda plan, side: {"State": {"Running": states[side]}}
        self.assertEqual(adapter._retained_live_api_slots(plan), {"old": "old", "new": "new"})
        states["new"] = False
        adapter.host.active.return_value = {"slot": "old", "revision": "a" * 40}
        with (
            patch("production_full_stack_host.os.path.lexists", return_value=False),
            self.assertRaisesRegex(ValueError, "journal authority"),
        ):
            adapter._retained_live_api_slots(plan)
        with (
            patch("production_full_stack_host.os.path.lexists", side_effect=[True, False, False]),
            patch("production_full_stack_host.Journal") as journal,
        ):
            journal.return_value.read.return_value = {"state": "pending", "plan": plan}
            self.assertEqual(adapter._retained_live_api_slots(plan), {"old": "old"})
            journal.return_value.read.return_value = {"state": "committed", "plan": plan}
            with (
                patch("production_full_stack_host.os.path.lexists",
                      side_effect=[True, False, False]),
                self.assertRaisesRegex(ValueError, "journal authority"),
            ):
                adapter._retained_live_api_slots(plan)
        states.update(old=False, new=True)
        adapter.host.active.return_value = {"slot": "new", "revision": "b" * 40}
        with (
            patch("production_full_stack_host.os.path.lexists", side_effect=[False, True, False]),
            patch("production_full_stack_host.Journal") as journal,
        ):
            journal.return_value.read.return_value = {"state": "committed", "plan": plan}
            self.assertEqual(adapter._retained_live_api_slots(plan), {"new": "new"})

    def test_runtime_go_gateway_policy_is_not_relaxed_and_live_slot_used(self):
        adapter = RuntimeFullStackHost.__new__(RuntimeFullStackHost)
        plan = {"gateway": "g", "new_slot": "new", "old_slot": "old", "api_ids": {}}
        adapter.plan = plan
        adapter.engine = Mock()
        adapter.engine.inspect.return_value = {"State": {"Health": {"Status": "healthy"}}}
        adapter.retained = Mock()
        adapter.retained.verify_retained.return_value = False
        adapter._retained_live_api_slots = lambda plan: {"old": "old"}
        with (
            patch("production_full_stack_host._exact_service", return_value="g"),
            patch("production_full_stack_host._docker", side_effect=[
                LEGACY_RETAINED_DJANGO_GATEWAY, CURRENT_RETAINED_DJANGO_GATEWAY,
            ]),
        ):
            self.assertFalse(adapter.verify_retained(plan))
        adapter.retained.verify_retained.assert_called_once_with({**plan, "new_slot": "old"})

class ScopeTests(unittest.TestCase):
    def test_schema_neutral_application_release(self):
        self.assertTrue(supported_paths({
            "apps/webhooks/usage.py", "apps/ingress/views.py", "uv.lock",
            ".github/workflows/ci.yml", "frontend/src/app/docs/page.tsx",
            "README.md", ".github/workflows/codeql.yml",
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
                self.assertFalse(supported_paths({"apps/webhooks/views.py", "README.md", path}))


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


    def test_exact_reviewed_testing_cleanup_schedule_only(self):
        # Exercise the exact historical activation, even after later settings changes.
        current = (Path(__file__).parent / "fixtures/testing-schedule-settings.txt").read_bytes()
        old = current.replace(TESTING_SCHEDULE_ADDITION, b"", 1)
        new = old.replace(
            TESTING_SCHEDULE_ANCHOR,
            TESTING_SCHEDULE_ANCHOR + TESTING_SCHEDULE_ADDITION,
            1,
        )
        self.assertEqual(hashlib.sha256(old).hexdigest(),
                         "6bbc6197a68ac5d5b5a1b71f16998da00a1241f53197f8f2bd4d08a4e3aa4dcf")
        self.assertEqual(hashlib.sha256(new).hexdigest(),
                         "ec01081caa60d18ede05e9554f065edb3ef478b13ae646a001061743dfde7dfa")
        self.assertTrue(_settings_schedule_delta(old,new))
        deployed_settings = (Path(__file__).resolve().parents[2] / SETTINGS_PATH).read_bytes()
        if deployed_settings != new:
            self.assertFalse(_settings_schedule_delta(old, deployed_settings))
        old_tree = {SETTINGS_PATH: TESTING_SCHEDULE_OLD}
        new_tree = {SETTINGS_PATH: TESTING_SCHEDULE_NEW, **TESTING_SCHEDULE_TASKS}

        def blob(entry, raw):
            return {"sha":entry[2], "encoding":"base64", "size":len(raw),
                    "content":base64.b64encode(raw).decode()}

        client=Mock()
        client.metadata.side_effect=[blob(TESTING_SCHEDULE_OLD,old),blob(TESTING_SCHEDULE_NEW,new)]
        paths={SETTINGS_PATH,*TESTING_SCHEDULE_TASKS}
        with patch("production_full_stack_host._revision_tree",side_effect=[old_tree,new_tree]):
            self.assertTrue(reviewed_testing_schedule(client,"a","b",paths))
        self.assertTrue(supported_runtime_paths(paths,testing_schedule=True))
        self.assertFalse(supported_runtime_paths(paths))
        self.assertFalse(reviewed_testing_schedule(client,"a","b",{"README.md"}))
        for invalid in (
            old, new.replace(b"60.0,",b"61.0,",1),
            new.replace(b'"expires": 55',b'"expires": 54',1),
            new.replace(b"prune_testing_simulations",b"another_task",1),
            new+b"DEBUG = True\n",
        ):
            self.assertFalse(_settings_schedule_delta(old,invalid))
        for bad in (
            {**new_tree, SETTINGS_PATH:("blob","120000",TESTING_SCHEDULE_NEW[2])},
            {**new_tree, SETTINGS_PATH:("blob","100644","a"*40)},
            {SETTINGS_PATH:TESTING_SCHEDULE_NEW},
        ):
            with (patch("production_full_stack_host._revision_tree",side_effect=[old_tree,bad]),
                  self.assertRaises(ValueError)):
                reviewed_testing_schedule(client,"a","b",paths)
        with self.assertRaises(ValueError):
            reviewed_testing_schedule(client,"a","b",paths|{"apps/ingress/migrations/9999.py"})
        client.metadata.side_effect=[blob(TESTING_SCHEDULE_OLD,old),
                                     blob(TESTING_SCHEDULE_NEW,new+b"DEBUG=True")]
        with (patch("production_full_stack_host._revision_tree",side_effect=[old_tree,new_tree]),
              self.assertRaises(ValueError)):
            reviewed_testing_schedule(client,"a","b",paths)

    def test_exact_new_security_migration_package_marker_only_with_initial_node(self):
        marker = "apps/security/migrations/__init__.py"
        node = "apps/security/migrations/0001_workspace_saml_configuration.py"
        blank = ("blob", "100644", "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        migration = ("blob", "100644", "a" * 40)
        self.assertFalse(supported_paths({marker, node}))
        self.assertTrue(supported_paths({marker, node}, allow_expansion=True))
        self.assertFalse(supported_paths(
            {"apps/other/migrations/__init__.py", node}, allow_expansion=True,
        ))
        with patch("production_full_stack_host._revision_tree", side_effect=[
            {}, {marker: blank, node: migration},
        ]):
            self.assertEqual(new_migration_files(None, "a", "b", {marker, node}),
                             {("security", "0001_workspace_saml_configuration")})
        for old, new, paths in (
            ({marker: blank}, {marker: blank, node: migration}, {marker, node}),
            ({}, {marker: ("blob", "100644", "b" * 40), node: migration}, {marker, node}),
            ({}, {marker: ("blob", "120000", blank[2]), node: migration}, {marker, node}),
            ({}, {marker: blank}, {marker}),
        ):
            with (
                patch("production_full_stack_host._revision_tree", side_effect=[old, new]),
                self.assertRaises(ValueError),
            ):
                new_migration_files(None, "a", "b", paths)

    def test_exact_new_destinations_migration_package_marker_only_with_initial_node(self):
        marker = "apps/destinations/migrations/__init__.py"
        node = "apps/destinations/migrations/0001_project_replay_runtime.py"
        blank = ("blob", "100644", "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        migration = ("blob", "100644", "a" * 40)
        self.assertFalse(supported_paths({marker, node}))
        self.assertTrue(supported_paths({marker, node}, allow_expansion=True))
        self.assertFalse(supported_paths(
            {"apps/other/migrations/__init__.py", node}, allow_expansion=True,
        ))
        with patch("production_full_stack_host._revision_tree", side_effect=[
            {}, {marker: blank, node: migration},
        ]):
            self.assertEqual(new_migration_files(None, "a", "b", {marker, node}),
                             {("destinations", "0001_project_replay_runtime")})
        for old, new, paths in (
            ({marker: blank}, {marker: blank, node: migration}, {marker, node}),
            ({}, {marker: ("blob", "100644", "b" * 40), node: migration}, {marker, node}),
            ({}, {marker: ("blob", "120000", blank[2]), node: migration}, {marker, node}),
            ({}, {marker: blank}, {marker}),
        ):
            with (
                patch("production_full_stack_host._revision_tree", side_effect=[old, new]),
                self.assertRaises(ValueError),
            ):
                new_migration_files(None, "a", "b", paths)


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


class PrivateApiRetirementTests(unittest.TestCase):
    def setUp(self):
        self.adapter = RuntimeFullStackHost.__new__(RuntimeFullStackHost)
        self.adapter.private_network = "commissioned"
        self.adapter.host = Mock()
        self.adapter.host._observe.return_value = True
        self.adapter.engine = Mock()
        self.adapter.engine.term_ready.return_value = True
        self.adapter.ingress = Mock()
        self.adapter.ingress.verify_ingress_retired.return_value = True
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.adapter.engine.signal_dir = Path(temp.name)
        self.plan = {
            "old_slot": "hookstride-prod-private-candidate-aaaaaaa",
            "new_slot": "hookstride-prod-private-candidate-bbbbbbb",
            "old_revision": "a" * 40, "revision": "b" * 40,
            "api_ids": {"old": "1" * 64, "new": "2" * 64},
        }
        self.adapter.plan = self.plan
        self.objects = {}
        for side, revision in (("old", "a" * 40), ("new", "b" * 40)):
            identity = self.plan["api_ids"][side]
            self.objects[identity] = {
                "Id": identity, "Name": "/" + self.plan[side + "_slot"],
                "Config": {"Labels": {"org.opencontainers.image.revision": revision}},
                "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
                "State": {
                    "Running": True, "Restarting": False, "Dead": False, "Paused": False,
                    "Status": "running", "ExitCode": 0, "OOMKilled": False, "Error": "",
                },
            }
        self.adapter.engine.inspect.side_effect = self.objects.__getitem__

        def fence(identity, policy):
            self.objects[identity]["HostConfig"]["RestartPolicy"]["Name"] = policy

        def term(identity):
            self.objects[identity]["State"].update(Running=False, Status="exited")

        self.adapter.engine.set_restart_policy.side_effect = fence
        self.adapter.engine.signal_term.side_effect = term
        profile = patch("production_full_stack_host._profile")
        self.addCleanup(profile.stop)
        profile.start()

    def test_previous_api_is_drained_before_previous_go_ingress(self):
        old, new = (self.plan["api_ids"][side] for side in ("old", "new"))
        self.adapter.ingress.retire_previous_ingress.side_effect = (
            lambda _: self.assertFalse(self.objects[old]["State"]["Running"])
        )
        self.adapter.retire_previous_ingress(self.plan)
        self.adapter.engine.set_restart_policy.assert_called_once_with(old, "no")
        self.adapter.engine.signal_term.assert_called_once_with(old)
        self.assertTrue(self.objects[new]["State"]["Running"])
        self.assertTrue(self.adapter.verify_ingress_retired(self.plan))
        self.adapter.retire_previous_ingress(self.plan)
        self.adapter.engine.signal_term.assert_called_once_with(old)

    def test_rollback_retires_only_candidate_api(self):
        old, new = (self.plan["api_ids"][side] for side in ("old", "new"))
        self.adapter.discard_candidate_ingress(self.plan)
        self.adapter.engine.signal_term.assert_called_once_with(new)
        self.assertTrue(self.objects[old]["State"]["Running"])
        self.adapter.host._observe.assert_called_with(self.plan["old_slot"])

    def test_unhealthy_route_prevents_any_fence(self):
        self.adapter.host._observe.return_value = False
        with self.assertRaisesRegex(ValueError, "verified serving route"):
            self.adapter.retire_previous_ingress(self.plan)
        self.adapter.engine.set_restart_policy.assert_not_called()
        self.adapter.engine.signal_term.assert_not_called()
        self.adapter.ingress.retire_previous_ingress.assert_not_called()

    def test_replaced_slot_refused_before_any_mutation(self):
        old = self.plan["api_ids"]["old"]
        self.objects[old]["Name"] = "/wrong-slot"
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.adapter.retire_previous_ingress(self.plan)
        self.adapter.engine.set_restart_policy.assert_not_called()
        self.adapter.engine.signal_term.assert_not_called()

    def test_legacy_runtime_receipt_cannot_authorize_api_retirement(self):
        self.plan.pop("api_ids")
        self.adapter.retire_previous_ingress(self.plan)
        self.adapter.engine.inspect.assert_not_called()
        self.adapter.engine.signal_term.assert_not_called()
        self.adapter.ingress.retire_previous_ingress.assert_called_once_with(self.plan)


def runtime_receipt(before, after, start):
    image = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64
    return {
        "schema_version": 2, "old_revision": before, "revision": after,
        "old_slot": "hookstride-prod-private-candidate-" + before[:7],
        "new_slot": "hookstride-prod-private-candidate-" + after[:7],
        "image": image, "run_id": 123, "run_attempt": 1,
        "images": {
            "django": image,
            "go": "ghcr.io/quarj0/hookstride-production-go@sha256:" + "e" * 64,
            "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@sha256:" + "f" * 64,
        },
        "old": {role: f"{i:064x}" for i, role in enumerate(RUNTIME_ROLES, start)},
        "new": {role: f"{i:064x}" for i, role in enumerate(RUNTIME_ROLES, start + 100)},
        "api_ids": {"old": f"{start + 50:064x}", "new": f"{start + 150:064x}"},
        "retained": {role: f"{i:064x}" for i, role in enumerate(RETAINED_ROLES, 1000)},
        "gateway": "9" * 64,
    }


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.previous = runtime_receipt("a" * 40, "b" * 40, 100)
        self.current = runtime_receipt("b" * 40, "c" * 40, 200)
        self.active = {"revision": self.current["revision"], "slot": self.current["new_slot"]}
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.pending = self.home / "pending-full-stack-rollout.json"
        for plan in (self.previous, self.current):
            path = self.home / ("full-stack-" + plan["revision"] + "-committed.json")
            journal = Journal(path)
            journal.begin(plan)
            journal.finish(plan, "committed")
        self.host = Mock()
        self.host.active.return_value = self.active
        self.host.public_healthy.return_value = True
        self.adapter = Mock()
        self.adapter.verify_release.return_value = True
        self.adapter.verify_ingress_retired.return_value = True
        self.adapter.ingress.engine.find_exact.return_value = None
        self.adapter.engine.find_exact.return_value = None
        self.id = self.previous["old"]["worker"]
        self.worker = {
            "Id": self.id, "Name": "/hookstride-prod-managed-worker-aaaaaaa",
            "Config": {"Labels": {
                "org.opencontainers.image.revision": "a" * 40, MANAGED: "true",
                "com.docker.compose.service": "worker", "com.docker.compose.project": "django",
            }},
            "HostConfig": {"RestartPolicy": {"Name": "no"}},
            "State": {
                "Running": False, "Restarting": False, "Dead": False,
                "Status": "exited", "ExitCode": 0, "OOMKilled": False, "Error": "",
            },
        }
        self.adapter.engine.project = "django"
        self.adapter.engine.find_exact.side_effect = (
            lambda identity: self.worker if identity == self.id else None
        )
        self.adapter.engine.inspect.return_value = self.worker

    def cleanup(self):
        with (
            patch("production_full_stack_host.HOST_HOME", self.home),
            patch("production_full_stack_host.PENDING", self.pending),
            patch("production_full_stack_host.runtime_recovery_adapter", return_value=self.adapter),
        ):
            cleanup_retired_runtime(self.host, self.active)

    def test_exact_chain_preserves_both_active_and_previous_generation(self):
        self.assertEqual(superseded_runtime_plan(self.current, self.previous), self.previous)
        self.cleanup()
        self.adapter.engine.remove_stopped.assert_called_once_with(self.id)
        self.adapter.ingress.engine.remove_stopped.assert_not_called()
        self.adapter.verify_release.assert_called_once_with(self.current)

    def test_mismatched_chain_cannot_authorize_removal(self):
        previous = {**self.previous, "new_slot": self.current["new_slot"]}
        with self.assertRaises(ValueError):
            superseded_runtime_plan(self.current, previous)
        previous = {**self.previous, "old": {
            **self.previous["old"], "worker": self.current["new"]["worker"],
        }}
        with self.assertRaisesRegex(ValueError, "overlaps"):
            superseded_runtime_plan(self.current, previous)

    def test_cleanup_refuses_live_obsolete_peer_or_unverified_route(self):
        self.worker["State"].update(Running=True, Status="running")
        with self.assertRaises(ValueError):
            self.cleanup()
        self.worker["State"].update(Running=False, Status="exited")
        self.adapter.verify_release.return_value = False
        with self.assertRaisesRegex(ValueError, "not verified"):
            self.cleanup()
        self.adapter.engine.remove_stopped.assert_not_called()

    def test_cleanup_leaves_unmanaged_commissioning_artifact_and_pending_journal(self):
        self.worker["Config"]["Labels"].pop(MANAGED)
        self.cleanup()
        self.adapter.engine.remove_stopped.assert_not_called()
        self.pending.touch()
        with self.assertRaisesRegex(ValueError, "Pending rollout"):
            self.cleanup()
        self.adapter.engine.remove_stopped.assert_not_called()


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
        self.assertTrue(supported_runtime_paths({
            "dataplane/main.go", "apps/webhooks/views.py", "README.md",
            ".github/workflows/codeql.yml", "frontend/package.json",
        }))
        for path in ("dataplane/schema.sql", "dataplane/authority.go", "dataplane/Dockerfile",
                     "deploy/egress/squid.conf", "config/settings.py"):
            self.assertFalse(supported_runtime_paths({path, "README.md", "dataplane/main.go"}))

    def test_only_exact_new_offline_observation_artifacts_are_excluded(self):
        paths = set(OFFLINE_OBSERVATION_BLOBS)
        new_tree = {
            path: ("blob", "100644", sha) for path, sha in OFFLINE_OBSERVATION_BLOBS.items()
        }
        mixed = paths | {"dataplane/main.go", "dataplane/production_unreviewed.sql"}
        with patch("production_full_stack_host._revision_tree", side_effect=[{}, new_tree]):
            remaining = without_reviewed_nonruntime_artifacts(None, "old", "new", mixed)
        self.assertEqual(remaining, {"dataplane/main.go", "dataplane/production_unreviewed.sql"})
        self.assertFalse(supported_runtime_paths(remaining))
        self.assertTrue(supported_runtime_paths(
            remaining - {"dataplane/production_unreviewed.sql"},
        ))

        for path in paths:
            for old, new in (
                ({path: ("blob", "100644", "a" * 40)}, new_tree),
                ({}, {**new_tree, path: ("blob", "100755", OFFLINE_OBSERVATION_BLOBS[path])}),
                ({}, {**new_tree, path: ("blob", "100644", "b" * 40)}),
                ({}, {key: value for key, value in new_tree.items() if key != path}),
            ):
                with (
                    self.subTest(path=path, old=old, new=new),
                    patch("production_full_stack_host._revision_tree", side_effect=[old, new]),
                ):
                    remaining = without_reviewed_nonruntime_artifacts(None, "old", "new", {path})
                    self.assertEqual(remaining, {path})
                    self.assertFalse(supported_runtime_paths(remaining))

    def test_independent_monitor_requires_exact_paired_transition(self):
        pins = INDEPENDENT_MONITOR_DEPENDENCY_TRANSITION
        old = {path: ("blob", "100644", pair[0]) for path, pair in pins.items()}
        new = {path: ("blob", "100644", pair[1]) for path, pair in pins.items()}
        paths = set(pins) | {"dataplane/main.go"}
        with patch("production_full_stack_host._revision_tree", side_effect=[old, new]):
            self.assertEqual(
                without_reviewed_nonruntime_artifacts(None, "old", "new", paths),
                {"dataplane/main.go"},
            )
        first, second = sorted(pins)
        for changed, before, after in (
            ({first}, old, new),
            (set(pins), {**old, first: ("blob", "100644", "a" * 40)}, new),
            (set(pins), old, {**new, second: ("blob", "100755", pins[second][1])}),
            (set(pins), old, {**new, second: ("blob", "100644", "b" * 40)}),
        ):
            with (
                self.subTest(changed=changed, before=before, after=after),
                patch("production_full_stack_host._revision_tree", side_effect=[before, after]),
            ):
                self.assertEqual(
                    without_reviewed_nonruntime_artifacts(None, "old", "new", changed), changed,
                )
                self.assertFalse(supported_runtime_paths(changed))

    def test_unreviewed_paths_never_skip_runtime_validation(self):
        paths = {"dataplane/another_draft.sql", "dataplane/main.go"}
        with patch("production_full_stack_host._revision_tree") as tree:
            self.assertEqual(
                without_reviewed_nonruntime_artifacts(None, "old", "new", paths), paths,
            )
            tree.assert_not_called()
        self.assertFalse(supported_runtime_paths(paths))

    def test_offline_bootstrap_renderer_is_not_a_runtime_migration(self):
        self.assertTrue(supported_runtime_paths({"deploy/go-production/render-fleet-bootstrap.sh"}))
        self.assertFalse(supported_runtime_paths({"deploy/go-production/fleet-roles.sql"}))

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
            patch("production_full_stack_host.ensure_runtime_proxy_bridge") as bridge,
        ):
            self.assertEqual(run_runtime(host, None), "eligible-for-runtime-staging")
        prepare.assert_not_called()
        bridge.assert_called_once_with(host.active.return_value, apply_changes=False)


if __name__ == "__main__":
    unittest.main()
