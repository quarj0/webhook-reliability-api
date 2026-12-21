"""Keep platform-added external networks from silently bypassing staging isolation."""

import json
import os
import subprocess
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from deploy.egress import enforce_worker_isolation, start_worker

HEADER = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
PRIVATE_V4 = HEADER + "eth0 0006F00A 00000000 0001 0 0 0 F8FFFFFF 0 0 0\n"
DEFAULT_V4 = HEADER + "eth1 00000000 0100000A 0003 0 0 0 00000000 0 0 0\n"
DEFAULT_V6 = "0" * 32 + " 00 " + "0" * 32 + " 00 " + "0" * 32 + " 00000100 0 0 00000003 eth1\n"


class StagingWorkerGateTests(TestCase):
    def test_private_routes_are_allowed_but_ipv4_and_ipv6_defaults_are_detected(self):
        self.assertEqual(start_worker.routed_interfaces(PRIVATE_V4, ""), set())
        self.assertEqual(start_worker.routed_interfaces(DEFAULT_V4, ""), {"eth1"})
        self.assertEqual(start_worker.routed_interfaces(PRIVATE_V4, DEFAULT_V6), {"eth1"})
        # A kernel reject route is not an Internet route.
        self.assertEqual(
            start_worker.routed_interfaces(PRIVATE_V4, DEFAULT_V6.replace("00000003", "00000200")),
            set(),
        )

    def test_external_route_prevents_worker_exec_before_it_can_consume_jobs(self):
        with (
            patch.dict(
                "os.environ",
                {"HOOKSTRIDE_API_DEV": "1", "WEBHOOK_EGRESS_PROXY": "http://10.240.241.3:3128"},
            ),
            patch("pathlib.Path.read_text", side_effect=[DEFAULT_V4, ""]),
            patch("os.execvp") as execute,
        ):
            self.assertEqual(start_worker.main(["celery", "-A", "config", "worker"]), 78)
            execute.assert_not_called()

    def test_unreadable_route_state_fails_closed(self):
        with (
            patch.dict(
                "os.environ",
                {"HOOKSTRIDE_API_DEV": "1", "WEBHOOK_EGRESS_PROXY": "http://10.240.241.3:3128"},
            ),
            patch("pathlib.Path.read_text", side_effect=OSError("unavailable")),
            patch("os.execvp") as execute,
        ):
            self.assertEqual(start_worker.main(["celery"]), 78)
            execute.assert_not_called()


class StagingHostRepairTests(TestCase):
    def worker(self, dev="1", project="staging"):
        return {
            "Config": {
                "Labels": {
                    "com.docker.compose.project": project,
                    "com.docker.compose.service": "worker",
                },
                "Env": ["HOOKSTRIDE_API_DEV=" + dev],
            }
        }

    def test_repair_selects_only_external_networks_and_keeps_broker_and_proxy_links(self):
        networks = [
            {"Name": "staging_backend", "Internal": True},
            {"Name": "staging_egress", "Internal": True},
            {"Name": "staging", "Internal": False},
        ]
        self.assertEqual(
            enforce_worker_isolation.validate_worker(self.worker(), "staging", networks),
            ["staging"],
        )

    def test_production_foreign_project_and_incomplete_topology_cannot_be_repaired(self):
        networks = [{"Name": "backend", "Internal": True}, {"Name": "egress", "Internal": True}]
        for worker, candidate_networks in (
            (self.worker(dev="0"), networks),
            (self.worker(project="production"), networks),
            (self.worker(), networks[:1]),
        ):
            with self.assertRaises(ValueError):
                enforce_worker_isolation.validate_worker(worker, "staging", candidate_networks)

    def test_restarting_worker_is_stopped_before_detaching_its_network(self):
        # Docker has already removed a restarting container's live endpoints.
        # Detaching before cancelling that restart loop fails even with --force.
        names = ["staging_backend", "staging_egress", "staging"]
        stopped = False
        running = False

        def daemon(*args):
            nonlocal stopped, running
            if args[:2] == ("ps", "-aq"):
                return "worker-id\n"
            if args[0] == "inspect":
                worker = self.worker()
                worker["NetworkSettings"] = {"Networks": dict.fromkeys(names, {})}
                return json.dumps([worker])
            if args[:2] == ("network", "inspect"):
                return json.dumps(
                    [{"Name": name, "Internal": name != "staging"} for name in args[2:]]
                )
            if args[0] == "stop":
                stopped = True
                return "worker-id"
            if args[:2] == ("network", "disconnect"):
                if not stopped:
                    raise RuntimeError("Container is not connected during automatic restart")
                names.remove(args[-2])
                return ""
            if args[0] == "start":
                self.assertNotIn("staging", names)
                running = True
                return "worker-id"
            if args[0] == "exec":
                self.assertTrue(running)
                return "PASS: isolated worker\n"
            self.fail("Unexpected Docker operation")

        with patch.object(enforce_worker_isolation, "docker", side_effect=daemon):
            self.assertEqual(
                enforce_worker_isolation.main(["--compose-project", "staging", "--repair"]), 0
            )


def fake_go_docker(tmp_path):
    docker = tmp_path / "docker"
    docker.write_text("""#!/bin/sh
set -eu
case "$1" in
    ps)
        test "$4" = label=com.docker.compose.project=fixture
        case "$6" in
            label=com.docker.compose.service=go-worker) echo go-worker-id;;
            label=com.docker.compose.service=go-destination-probe) echo probe-id;;
            *) exit 89;;
        esac;;
    inspect)
        id="$4"
        case "$3" in
            *com.docker.compose.project*) echo fixture;;
            *com.docker.compose.service*)
                if [ "$id" = probe-id ]; then echo go-destination-probe; else echo go-worker; fi;;
            *HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER=1*) echo staging;;
            *HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY=http://hookstride-go-delivery-egress:3128*)
                echo staging;;
            *Config.Cmd*) echo '["serve-probes"]';;
            *Aliases*)
                if [ "${BAD_ALIAS:-}" = 1 ]; then
                    echo wrong
                else
                    echo hookstride-go-destination-probe
                fi;;
            *NetworkSettings.Networks*)
                if [ "$id" = probe-id ]; then
                    printf '%s\\n' staging-dashboard fixture_delivery-egress
                    if [ "${BAD_NET:-}" = 1 ]; then echo unexpected; fi
                else
                    printf '%s\\n' fixture_worker-db fixture_delivery-egress
                fi
                if [ ! -f "$TRACE.$id" ]; then echo fixture; fi;;
            *) exit 90;;
        esac;;
    network)
        case "$2" in
            inspect)
                if [ "$5" = fixture ] || [ "$5" = unexpected ]; then
                    echo false
                else
                    echo true
                fi;;
            disconnect)
                test "$3" = --force
                test "$4" = fixture
                test -f "$TRACE.$5.stop"
                touch "$TRACE.$5";;
            *) exit 91;;
        esac;;
    stop) touch "$TRACE.$2.stop";;
    start) test -f "$TRACE.$2"; touch "$TRACE.$2.start";;
    exec)
        test -f "$TRACE.$2.start"
        test "$3" = /hookstride-data-plane
        case "$2:$4" in
            go-worker-id:check-worker-network|probe-id:check-worker-network) ;;
            probe-id:check-probe-health) touch "$TRACE.probe-health";;
            *) exit 93;;
        esac;;
    *) exit 92;;
esac
""")
    docker.chmod(0o700)
    trace = tmp_path / "trace"
    return trace, {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TRACE": str(trace)}


def test_go_coolify_isolation_command_repairs_worker_and_probe(tmp_path):
    trace, env = fake_go_docker(tmp_path)
    script = Path(__file__).resolve().parents[1] / "deploy/egress/enforce_worker_isolation.sh"
    result = subprocess.run(
        ["sh", str(script), "fixture", "--repair", "go"],
        env=env, capture_output=True, text=True, check=False, timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    for suffix in (".go-worker-id", ".probe-id", ".probe-health"):
        assert Path(str(trace) + suffix).exists()


def test_probe_repair_rejects_unrecognized_topology_and_inspect_never_disconnects(tmp_path):
    trace, env = fake_go_docker(tmp_path)
    script = Path(__file__).resolve().parents[1] / "deploy/egress/enforce_go_probe_isolation.sh"
    for mode, extra in (
        ("--inspect", {}),
        ("--repair", {"BAD_ALIAS": "1"}),
        ("--repair", {"BAD_NET": "1"}),
    ):
        result = subprocess.run(
            ["sh", str(script), "fixture", mode],
            env={**env, **extra}, capture_output=True, text=True, check=False, timeout=5,
        )
        assert result.returncode != 0, result.stdout + result.stderr
        assert not Path(str(trace) + ".probe-id.stop").exists()
