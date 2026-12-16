"""Exact profile and lifecycle tests (mock engine, no production socket)."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from production_full_stack_docker import MANAGED, DockerEngine, clone_request, verify_peer

OLD, NEW = "a" * 64, "b" * 64
IMAGE = "sha256:" + "c" * 64
REV = "d" * 40


def fixture():
    return {
        "Id": OLD, "Image": "sha256:" + "e" * 64,
        "Config": {"Hostname": "old", "Image": "old:tag", "Env": ["TOKEN=fixture-secret"],
                   "Cmd": ["worker"], "Labels": {"com.docker.compose.service": "worker"}},
        "HostConfig": {"Privileged": False, "NetworkMode": "isolated",
                       "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}},
        "Mounts": [],
        "NetworkSettings": {"Networks": {
            "isolated": {"IPAMConfig": {"IPv4Address": "10.240.242.2"},
                         "Aliases": ["worker"], "IPAddress": "10.240.242.2"},
            "backend": {"IPAMConfig": None, "Aliases": ["worker"], "IPAddress": "172.18.0.3"},
        }},
    }


class CloneTests(unittest.TestCase):
    def setUp(self):
        self.old = fixture()
        self.request = clone_request(self.old, IMAGE, REV)
        self.new = copy.deepcopy(self.old)
        self.new["Id"] = NEW
        self.new["Image"] = IMAGE
        self.new["Config"]["Hostname"] = "new"
        self.new["Config"]["Labels"] = self.request["Labels"]
        self.new["HostConfig"] = self.request["HostConfig"]

    def test_preserves_fixed_address_without_dynamic_address(self):
        endpoints = self.request["NetworkingConfig"]["EndpointsConfig"]
        self.assertEqual(endpoints["isolated"]["IPAMConfig"]["IPv4Address"], "10.240.242.2")
        self.assertNotIn("IPAddress", endpoints["backend"])
        self.assertEqual(self.request["HostConfig"]["RestartPolicy"]["Name"], "no")
        self.assertEqual(self.request["Labels"][MANAGED], "true")
        self.assertNotIn("Hostname", self.request)
        verify_peer(self.old, self.new, IMAGE, REV)

    def test_rejects_runtime_drift(self):
        self.new["HostConfig"]["Privileged"] = True
        with self.assertRaises(ValueError):
            verify_peer(self.old, self.new, IMAGE, REV)

    def test_rejects_network_drift(self):
        self.new["NetworkSettings"]["Networks"]["uplink"] = {}
        with self.assertRaises(ValueError):
            verify_peer(self.old, self.new, IMAGE, REV)

    def test_rejects_secret_drift(self):
        self.new["Config"]["Env"] = ["TOKEN=wrong"]
        with self.assertRaises(ValueError):
            verify_peer(self.old, self.new, IMAGE, REV)

    def test_rejects_unsupported_primary_network(self):
        self.old["HostConfig"]["NetworkMode"] = "host"
        with self.assertRaises(ValueError):
            clone_request(self.old, IMAGE, REV)


class ShutdownReadinessTests(unittest.TestCase):
    def test_unready_pid_one_is_not_fenced_or_signalled(self):
        engine = DockerEngine("fixture")
        engine.inspect = Mock(return_value={"State": {"Running": True}})
        engine.term_ready = Mock(return_value=False)
        with (patch("production_full_stack_docker.time.monotonic", side_effect=[0, 31]),
              patch("production_full_stack_docker.graceful_stop") as stop,
              self.assertRaisesRegex(RuntimeError, "handler unavailable: beat")):
            engine.stop("beat", OLD)
        stop.assert_not_called()

    def test_ready_pid_one_proceeds_to_bounded_drain(self):
        engine = DockerEngine("fixture")
        engine.inspect = Mock(return_value={"State": {"Running": True}})
        engine.term_ready = Mock(return_value=True)
        with patch("production_full_stack_docker.graceful_stop") as stop:
            engine.stop("worker", OLD)
        stop.assert_called_once_with(engine, "worker", OLD)


class GoLifecycleTests(unittest.TestCase):
    def test_go_signal_probe_runs_binary_not_python(self):
        engine = DockerEngine("hookstride-go-production")
        engine.inspect = Mock(return_value={
            "Id": OLD, "Config": {"Labels": {
                "com.docker.compose.project": engine.project,
                "com.docker.compose.service": "go-worker",
            }},
        })
        with patch("production_full_stack_docker.subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertTrue(engine.term_ready(OLD))
            self.assertEqual(run.call_args.args[0][-2:],
                             ["/hookstride-data-plane", "check-signal-ready"])

    def test_go_gateway_uses_python_signal_probe(self):
        engine = DockerEngine("hookstride-go-production")
        engine.inspect = Mock(return_value={
            "Id": OLD, "Config": {"Labels": {
                "com.docker.compose.project": engine.project,
                "com.docker.compose.service": "database-gateway",
            }},
        })
        with patch("production_full_stack_docker.subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertTrue(engine.term_ready(OLD))
            self.assertEqual(run.call_args.args[0][-4:-1], ["python", "-B", "-c"])

    def test_go_project_cannot_operate_django_roles(self):
        engine = DockerEngine("hookstride-go-production")
        engine.request = Mock()
        with self.assertRaises(ValueError):
            engine.containers("worker")
        engine.request.assert_not_called()

    def test_django_project_cannot_operate_go_roles(self):
        engine = DockerEngine("fixture")
        engine.request = Mock()
        with self.assertRaises(ValueError):
            engine.containers("go-worker")
        engine.request.assert_not_called()


class ResumableStartTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.signals = Path(directory.name)
        self.engine = DockerEngine("fixture", signal_dir=self.signals)
        self.marker = self.signals / OLD
        self.marker.write_bytes(b"TERM\n")
        self.marker.chmod(0o600)
        self.old = fixture()
        self.old["Config"]["Labels"]["com.docker.compose.project"] = "fixture"
        self.old["HostConfig"]["RestartPolicy"]["Name"] = "no"
        self.old["State"] = {
            "Running": False, "Status": "exited", "Restarting": False,
            "Dead": False, "ExitCode": 0, "OOMKilled": False, "Error": "",
        }
        self.peer = copy.deepcopy(self.old)
        self.peer["Id"] = NEW
        self.engine.inspect = Mock(side_effect=lambda identity: copy.deepcopy(
            self.old if identity == OLD else self.peer
        ))
        self.engine.containers = Mock(side_effect=lambda role: (
            [{"Id": OLD}] if self.old["State"]["Running"] else []
        ))
        self.engine.request = Mock()

    def test_crash_after_start_resumes_without_stale_marker(self):
        def interrupted_start(*args, **kwargs):
            self.assertFalse(self.marker.exists())
            self.old["State"].update(Running=True, Status="running")
            raise KeyboardInterrupt

        self.engine.request.side_effect = interrupted_start
        with self.assertRaises(KeyboardInterrupt):
            self.engine.start("worker", OLD, NEW)
        self.assertEqual(self.old["HostConfig"]["RestartPolicy"]["Name"], "no")
        self.engine.request.reset_mock()
        self.engine.start("worker", OLD, NEW)
        self.engine.request.assert_not_called()

    def test_crash_before_start_retries_with_retired_marker(self):
        self.engine.request.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.engine.start("worker", OLD, NEW)
        self.assertFalse(self.marker.exists())
        self.engine.request.side_effect = None
        self.engine.start("worker", OLD, NEW)
        self.assertEqual(self.engine.request.call_count, 2)

    def test_uncertain_running_drain_refused(self):
        self.old["State"].update(Running=True, Status="running")
        with self.assertRaisesRegex(ValueError, "Previously signalled"):
            self.engine.start("worker", OLD, NEW)
        self.assertTrue(self.marker.exists())
        self.engine.request.assert_not_called()

    def test_peer_still_running_preserves_marker(self):
        self.peer["State"].update(Running=True, Status="running")
        with self.assertRaises(ValueError):
            self.engine.start("worker", OLD, NEW)
        self.assertTrue(self.marker.exists())
        self.engine.request.assert_not_called()

    def test_nonclean_exit_preserves_marker(self):
        self.old["State"]["ExitCode"] = 137
        with self.assertRaises(ValueError):
            self.engine.start("worker", OLD, NEW)
        self.assertTrue(self.marker.exists())
        self.engine.request.assert_not_called()

    def test_untrusted_marker_refused(self):
        self.marker.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "Untrusted drain marker"):
            self.engine.start("worker", OLD, NEW)
        self.engine.request.assert_not_called()

    def test_failed_directory_sync_prevents_start(self):
        with (patch("production_full_stack_docker.os.fsync", side_effect=OSError),
              self.assertRaises(OSError)):
            self.engine.start("worker", OLD, NEW)
        self.engine.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
