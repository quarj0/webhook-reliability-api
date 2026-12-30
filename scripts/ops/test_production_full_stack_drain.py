"""Fixture tests for graceful shutdown; no real Docker commands are executed."""
import copy
import unittest

from production_full_stack_drain import graceful_stop, require_stopped_peer

ID = "a" * 64


class Engine:
    project = "fixture"

    def __init__(self):
        self.value = {
            "Id": ID, "Config": {"Labels": {
                "com.docker.compose.project": self.project,
                "com.docker.compose.service": "worker",
            }},
            "HostConfig": {"RestartPolicy": {"Name": "unless-stopped",
                                            "MaximumRetryCount": 0}},
            "State": {"Running": True, "Restarting": False, "Dead": False,
                      "Paused": False, "Status": "running", "OOMKilled": False,
                      "ExitCode": 0, "Error": ""},
        }
        self.actions = []
        self.now = 0
        self.exit_after = 2
        self.exit_code = 0
        self.signalled = False

    def inspect(self, identity):
        if self.signalled and self.now >= self.exit_after:
            self.value["State"].update(Running=False, Status="exited", ExitCode=self.exit_code)
        return copy.deepcopy(self.value)

    def set_restart_policy(self, identity, policy):
        self.actions.append(("restart", identity, policy))
        self.value["HostConfig"]["RestartPolicy"]["Name"] = policy

    def signal_term(self, identity):
        self.actions.append(("TERM", identity))
        self.signalled = True

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class DrainTests(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()

    def drain(self):
        graceful_stop(self.engine, "worker", ID, timeout=5,
                      clock=self.engine.clock, sleep=self.engine.sleep)

    def test_fence_then_term_then_clean_exit(self):
        self.drain()
        self.assertEqual(self.engine.actions, [("restart", ID, "no"), ("TERM", ID)])
        require_stopped_peer(self.engine, "worker", ID)
        self.drain()
        self.assertEqual(len(self.engine.actions), 2)

    def test_timeout_keeps_fence_without_escalation(self):
        self.engine.exit_after = 99
        with self.assertRaises(TimeoutError):
            self.drain()
        self.assertEqual(self.engine.actions, [("restart", ID, "no"), ("TERM", ID)])
        with self.assertRaises(ValueError):
            require_stopped_peer(self.engine, "worker", ID)

    def test_nonzero_exit_not_clean(self):
        self.engine.exit_code = 137
        with self.assertRaises(RuntimeError):
            self.drain()
        with self.assertRaises(ValueError):
            require_stopped_peer(self.engine, "worker", ID)

    def test_wrong_identity_or_role_refused_before_mutation(self):
        self.engine.value["Id"] = "b" * 64
        with self.assertRaises(ValueError):
            self.drain()
        self.assertEqual(self.engine.actions, [])

    def test_restart_fence_failure_does_not_signal(self):
        self.engine.set_restart_policy = lambda *_: None
        with self.assertRaises(ValueError):
            self.drain()
        self.assertEqual(self.engine.actions, [])

    def test_created_peer_is_safe_only_when_fenced(self):
        self.engine.value["State"].update(Running=False, Status="created")
        with self.assertRaises(ValueError):
            self.drain()
        self.engine.value["HostConfig"]["RestartPolicy"]["Name"] = "no"
        self.drain()
        require_stopped_peer(self.engine, "worker", ID)
        self.assertEqual(self.engine.actions, [])

    def test_paused_worker_never_signalled(self):
        self.engine.value["State"]["Paused"] = True
        with self.assertRaises(ValueError):
            self.drain()
        self.assertEqual(self.engine.actions, [("restart", ID, "no")])


if __name__ == "__main__":
    unittest.main()
