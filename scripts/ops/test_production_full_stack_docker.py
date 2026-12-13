"""Exact profile and lifecycle tests (mock engine, no production socket)."""
import copy
import unittest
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


if __name__ == "__main__":
    unittest.main()
