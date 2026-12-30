"""Fault-injection checks using fake services; no live Docker access."""
import copy
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from production_full_stack_transaction import (
    INGRESS_ROLES,
    RETAINED_ROLES,
    ROLES,
    RUNTIME_ROLES,
    SINGLETON_ROLES,
    Journal,
    apply,
    recover,
    validate,
)

OLD = "a" * 40
NEW = "b" * 40


class SimulatedCrash(BaseException):
    pass


def plan():
    return {
        "revision": NEW, "old_revision": OLD,
        "old_slot": "hookstride-prod-private-api-" + OLD[:7],
        "new_slot": "hookstride-prod-private-candidate-" + NEW[:7],
        "image": "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64,
        "run_id": 123, "run_attempt": 1,
        "old": {r: f"{i:064x}" for i, r in enumerate(ROLES, 1)},
        "new": {r: f"{i:064x}" for i, r in enumerate(ROLES, 4)},
        "gateway": "f" * 64,
    }


class FakeHost:
    def __init__(self, spec):
        self.spec = spec
        self.running = set(spec["old"].values())
        self.route = spec["old_slot"]
        self.actions = []
        self.failure = None
        self.crash = None
        self.rollback_failure = False
        self.fenced = True
        self.locked = False
        self.prepared = True

    @contextmanager
    def lock(self):
        if self.locked:
            raise RuntimeError("duplicate writer")
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def act(self, action):
        if not self.locked:
            raise AssertionError("write without lock")
        self.actions.append(action)
        if self.crash == action:
            self.crash = None
            raise SimulatedCrash(action)
        if self.failure == action:
            self.failure = None
            raise RuntimeError(action)

    def require_recovery_fence(self):
        return self.fenced

    def validate_prepared(self, spec):
        return self.prepared and spec == self.spec and self.verify_restored(spec)

    def validate_recovery(self, spec):
        if spec != self.spec:
            raise RuntimeError("unknown plan")

    def ensure_stopped(self, role, identity):
        if identity not in (self.spec["old"][role], self.spec["new"][role]):
            raise RuntimeError("unexpected container")
        self.running.discard(identity)
        self.act(("stop", identity))

    def ensure_running(self, role, identity, peer):
        if peer in self.running:
            raise RuntimeError("duplicate singleton")
        self.running.add(identity)
        self.act(("start", identity))

    def verify_new_services(self, spec):
        return self.running == set(spec["new"].values())

    def switch_route(self, spec):
        self.route = spec["new_slot"]
        self.act(("route", self.route))

    def restore_route(self, spec):
        if self.rollback_failure:
            raise RuntimeError("route recovery refused")
        if self.route not in (spec["old_slot"], spec["new_slot"]):
            raise RuntimeError("unexpected route")
        self.route = spec["old_slot"]
        self.act(("restore", self.route))

    def verify_release(self, spec):
        return self.verify_new_services(spec) and self.route == spec["new_slot"]

    def verify_restored(self, spec):
        return self.running == set(spec["old"].values()) and self.route == spec["old_slot"]


class FullStackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = Journal(Path(temp.name) / "pending.json")
        self.plan = plan()
        self.host = FakeHost(self.plan)

    def run_apply(self):
        return apply(self.host, self.journal, self.plan, approved_revision=NEW)

    def test_order_and_terminal_recovery(self):
        self.assertEqual(self.run_apply(), "committed")
        expected = [("stop", self.plan["old"][r]) for r in ("beat", "worker", "delivery-recovery")]
        expected += [("start", self.plan["new"][r])
                     for r in ("delivery-recovery", "worker", "beat")]
        expected += [("route", self.plan["new_slot"])]
        self.assertEqual(self.host.actions, expected)
        self.assertEqual(recover(self.host, self.journal), "committed")
        self.assertEqual(self.host.actions, expected)

    def test_rollback_keeps_recovery_running_until_last_stop_and_restarts_it_first(self):
        self.host.failure = ("route", self.plan["new_slot"])
        with self.assertRaises(RuntimeError):
            self.run_apply()
        actions = self.host.actions
        last_stop = actions.index(("stop", self.plan["new"]["delivery-recovery"]))
        self.assertEqual(actions[last_stop + 1], ("start", self.plan["old"]["delivery-recovery"]))
        self.assertTrue(self.host.verify_restored(self.plan))

    def test_requires_exact_approval_and_fence(self):
        with self.assertRaises(ValueError):
            apply(self.host, self.journal, self.plan, approved_revision=OLD)
        self.host.fenced = False
        with self.assertRaises(ValueError):
            self.run_apply()
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.host.actions, [])

    def test_preflight_failure_leaves_no_journal(self):
        self.host.prepared = False
        with self.assertRaises(ValueError):
            self.run_apply()
        self.assertFalse(self.journal.exists())

    def test_failure_after_new_route_rolls_back(self):
        self.host.failure = ("route", self.plan["new_slot"])
        with self.assertRaises(RuntimeError):
            self.run_apply()
        self.assertTrue(self.host.verify_restored(self.plan))
        self.assertEqual(self.journal.read()["state"], "rolled-back")

    def test_every_interrupted_action_recovers_old_services(self):
        points = [("stop", self.plan["old"][r]) for r in reversed(ROLES)]
        points += [("start", self.plan["new"][r]) for r in ROLES]
        points += [("route", self.plan["new_slot"])]
        for point in points:
            with self.subTest(point=point), tempfile.TemporaryDirectory() as directory:
                journal = Journal(Path(directory) / "pending.json")
                host = FakeHost(self.plan)
                host.crash = point
                with self.assertRaises(SimulatedCrash):
                    apply(host, journal, self.plan, approved_revision=NEW)
                self.assertEqual(journal.read()["state"], "pending")
                self.assertEqual(recover(host, journal), "rolled-back")
                self.assertTrue(host.verify_restored(self.plan))

    def test_failed_rollback_preserves_journal(self):
        self.host.failure = ("route", self.plan["new_slot"])
        self.host.rollback_failure = True
        with self.assertRaises(RuntimeError):
            self.run_apply()
        self.assertEqual(self.journal.read()["state"], "pending")
        self.host.rollback_failure = False
        self.assertEqual(recover(self.host, self.journal), "rolled-back")

    def test_unknown_route_refuses_recovery(self):
        self.journal.begin(self.plan)
        self.host.route = "unexpected"
        with self.assertRaises(RuntimeError):
            recover(self.host, self.journal)
        self.assertEqual(self.journal.read()["state"], "pending")

    def test_no_second_apply_with_existing_journal(self):
        self.journal.begin(self.plan)
        with self.assertRaises(ValueError):
            self.run_apply()
        self.assertEqual(self.host.actions, [])

    def test_duplicate_container_rejected(self):
        spec = copy.deepcopy(self.plan)
        spec["new"]["worker"] = spec["old"]["worker"]
        with self.assertRaises(ValueError):
            apply(self.host, self.journal, spec, approved_revision=NEW)

    def test_symlink_journal_refused(self):
        target = self.journal.path.with_name("target")
        target.write_text("not a journal")
        self.journal.path.symlink_to(target)
        with self.assertRaises(OSError):
            recover(self.host, self.journal)
        self.assertEqual(target.read_text(), "not a journal")

    def test_insecure_parent_refused(self):
        os.chmod(self.journal.path.parent, 0o755)
        with self.assertRaises(ValueError):
            Journal(self.journal.path)


class RuntimeFakeHost(FakeHost):
    def __init__(self, spec):
        super().__init__(spec)
        self.running.update(spec["retained"].values())
        self.retained_healthy = True
        self.candidate_ready = True

    def verify_retained(self, spec):
        return self.retained_healthy and set(spec["retained"].values()) <= self.running

    def verify_previous_ingress(self, spec):
        return all(spec["old"][role] in self.running for role in INGRESS_ROLES)

    def start_candidate_ingress(self, spec):
        for role in INGRESS_ROLES:
            self.running.add(spec["new"][role])
            self.act(("stage-ingress", spec["new"][role]))

    def verify_candidate_ingress(self, spec):
        return self.candidate_ready and all(
            spec["new"][role] in self.running for role in INGRESS_ROLES
        )

    def discard_candidate_ingress(self, spec):
        for role in INGRESS_ROLES:
            self.running.discard(spec["new"][role])
            self.act(("discard-ingress", spec["new"][role]))

    def verify_new_services(self, spec):
        expected = set(spec["new"].values()) | set(spec["retained"].values())
        allowed = expected | {spec["old"][role] for role in INGRESS_ROLES}
        return expected <= self.running <= allowed

    def retire_previous_ingress(self, spec):
        if self.route != spec["new_slot"]:
            raise RuntimeError("Cannot retire ingress before cutover")
        for role in reversed(INGRESS_ROLES):
            identity = spec["old"][role]
            if identity in self.running:
                self.running.remove(identity)
                self.act(("retire-ingress", identity))

    def verify_ingress_retired(self, spec):
        return all(spec["old"][role] not in self.running for role in INGRESS_ROLES)

    def verify_restored(self, spec):
        expected = set(spec["old"].values()) | set(spec["retained"].values())
        return self.running == expected and self.route == spec["old_slot"]

    def switch_route(self, spec):
        if not self.verify_previous_ingress(spec) or not self.verify_candidate_ingress(spec):
            raise RuntimeError("Ingress handoff would interrupt service")
        super().switch_route(spec)


class RuntimeTransactionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = Journal(Path(temp.name) / "pending.json")
        self.plan = plan()
        self.plan.update(
            schema_version=2,
            images={
                "django": self.plan["image"],
                "go": "ghcr.io/quarj0/hookstride-production-go@sha256:" + "a" * 64,
                "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@sha256:" + "b" * 64,
            },
            old={r: f"{i:064x}" for i, r in enumerate(RUNTIME_ROLES, 100)},
            new={r: f"{i:064x}" for i, r in enumerate(RUNTIME_ROLES, 200)},
            retained={r: f"{i:064x}" for i, r in enumerate(RETAINED_ROLES, 300)},
        )
        self.host = RuntimeFakeHost(self.plan)

    def test_existing_adapter_cannot_apply_or_recover_full_runtime(self):
        with self.assertRaisesRegex(ValueError, "not been commissioned"):
            apply(self.host, self.journal, self.plan, approved_revision=NEW)
        self.assertFalse(self.journal.exists())
        self.journal.begin(self.plan)
        with self.assertRaisesRegex(ValueError, "commissioned adapter"):
            recover(self.host, self.journal)
        self.assertEqual(self.host.actions, [])

    def test_dependency_order_and_recovery_in_simulation(self):
        self.host.supports_runtime_v2 = True
        self.assertEqual(
            apply(self.host, self.journal, self.plan, approved_revision=NEW), "committed",
        )
        expected = [("stage-ingress", self.plan["new"][r]) for r in INGRESS_ROLES]
        stop_roles = [r for r in reversed(SINGLETON_ROLES) if r != "delivery-recovery"]
        start_roles = [r for r in SINGLETON_ROLES if r != "delivery-recovery"]
        expected += [("stop", self.plan["old"][r]) for r in (*stop_roles, "delivery-recovery")]
        expected += [("start", self.plan["new"][r]) for r in ("delivery-recovery", *start_roles)]
        expected += [("route", self.plan["new_slot"])]
        expected += [("retire-ingress", self.plan["old"][r]) for r in reversed(INGRESS_ROLES)]
        self.assertEqual(self.host.actions, expected)
        self.assertEqual(recover(self.host, self.journal), "committed")
        self.assertEqual(self.host.actions, expected)
        self.assertTrue(self.host.verify_ingress_retired(self.plan))

    def test_interrupted_committed_retirement_never_restores_old_route(self):
        self.host.supports_runtime_v2 = True
        self.host.crash = ("retire-ingress", self.plan["old"][INGRESS_ROLES[-1]])
        with self.assertRaises(SimulatedCrash):
            apply(self.host, self.journal, self.plan, approved_revision=NEW)
        self.assertEqual(self.journal.read()["state"], "committed")
        self.assertEqual(self.host.route, self.plan["new_slot"])
        self.assertEqual(recover(self.host, self.journal), "committed")
        self.assertTrue(self.host.verify_ingress_retired(self.plan))
        self.assertNotIn(("restore", self.plan["old_slot"]), self.host.actions)

    def test_failed_committed_retirement_preserves_new_route_and_journal(self):
        self.host.supports_runtime_v2 = True
        self.host.failure = ("retire-ingress", self.plan["old"][INGRESS_ROLES[-1]])
        with self.assertRaises(RuntimeError):
            apply(self.host, self.journal, self.plan, approved_revision=NEW)
        self.assertEqual(self.journal.read()["state"], "committed")
        self.assertEqual(self.host.route, self.plan["new_slot"])
        self.host.retained_healthy = False
        with self.assertRaisesRegex(ValueError, "Stable infrastructure changed"):
            recover(self.host, self.journal)
        self.host.retained_healthy = True
        self.assertEqual(recover(self.host, self.journal), "committed")
        self.assertTrue(self.host.verify_ingress_retired(self.plan))

    def test_interrupted_runtime_update_restores_previous_generation(self):
        self.host.supports_runtime_v2 = True
        self.host.crash = ("start", self.plan["new"]["go-worker"])
        with self.assertRaises(SimulatedCrash):
            apply(self.host, self.journal, self.plan, approved_revision=NEW)
        self.assertEqual(recover(self.host, self.journal), "rolled-back")
        self.assertTrue(self.host.verify_restored(self.plan))

    def test_unready_candidate_never_stops_serving_ingress_or_consumers(self):
        self.host.supports_runtime_v2 = True
        self.host.candidate_ready = False
        with self.assertRaisesRegex(ValueError, "Candidate ingress not ready"):
            apply(self.host, self.journal, self.plan, approved_revision=NEW)
        self.assertTrue(self.host.verify_restored(self.plan))
        old_ids = set(self.plan["old"].values()) | set(self.plan["retained"].values())
        self.assertFalse(any(action == "stop" and identity in old_ids
                             for action, identity in self.host.actions))

    def test_api_slot_ids_round_trip_and_cannot_alias_any_runtime_role(self):
        spec = copy.deepcopy(self.plan)
        spec["api_ids"] = {"old": "f" * 63 + "1", "new": "f" * 63 + "2"}
        self.journal.begin(spec)
        self.assertEqual(self.journal.read()["plan"], spec)
        for ids in (
            {"new": spec["api_ids"]["new"]},
            {"old": spec["gateway"], "new": spec["api_ids"]["new"]},
            {"old": spec["new"]["go-worker"], "new": spec["api_ids"]["new"]},
            {"old": spec["api_ids"]["new"], "new": spec["api_ids"]["new"]},
        ):
            invalid = {**spec, "api_ids": ids}
            with self.assertRaises(ValueError):
                validate(invalid)

    def test_incomplete_or_wrong_runtime_image_set_refused(self):
        self.host.supports_runtime_v2 = True
        for invalid in (
            {"go": self.plan["images"]["go"]},
            {**self.plan["images"], "go": self.plan["images"]["go_egress"]},
            {**self.plan["images"], "django": self.plan["images"]["go"]},
        ):
            spec = copy.deepcopy(self.plan)
            spec["images"] = invalid
            with self.assertRaises(ValueError):
                apply(self.host, self.journal, spec, approved_revision=NEW)
        self.assertEqual(self.host.actions, [])


if __name__ == "__main__":
    unittest.main()

