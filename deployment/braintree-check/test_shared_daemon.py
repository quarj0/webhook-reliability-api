"""Synthetic unit and Compose-render checks; never inspect a real Docker daemon."""

import ipaddress
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import prepare_shared_daemon as prep

PROJECT = "hs-bt-render-1"
SUBNET = "10.231.250.0/29"
OCCUPIED = (
    {ipaddress.ip_network(net) for net in ("10.1.0.0/16", "172.17.0.0/16")},
    {"hs-bt-existing_control-db", "hs-bt-taken-capture"},
    {"hs-bt-image-go:local"},
)
COMPOSE = ["docker", "compose"]


class SharedDaemonTests(unittest.TestCase):
    def test_reject_occupied_or_invalid_values(self):
        cases = [
            ("10.240.245.0/29", PROJECT), ("10.1.0.0/29", PROJECT),
            ("172.17.0.8/29", PROJECT), ("10.231.250.3/29", PROJECT),
            ("10.231.250.0/28", PROJECT), ("203.0.113.0/29", PROJECT),
            ("fd12::/29", PROJECT), ("10.231.250.0/29;id", PROJECT),
            (SUBNET, "hs-bt-existing"), (SUBNET, "hs-bt-taken"), (SUBNET, "hs-bt-image"),
            (SUBNET, "hookstride-go-staging"),
        ]
        for value, project in cases:
            with self.subTest(value=value, project=project), self.assertRaises(ValueError):
                prep.verify_request(value, project, OCCUPIED)

    def test_does_not_connect_to_an_inactive_socket_activated_daemon(self):
        socket_info = SimpleNamespace(st_uid=0, st_mode=stat.S_IFSOCK)
        with (patch.object(prep.os, "stat", return_value=socket_info),
              patch.object(prep.os, "geteuid", return_value=0),
              patch.object(prep, "read_command", return_value="0"),
              patch.object(prep.socket, "socket") as connect,
              self.assertRaises(ValueError)):
            prep.local_daemon()
        connect.assert_not_called()

    def test_requires_configured_ipv4_pools_and_reserves_entire_base(self):
        for raw in ("null", "[]", '[{"Base":"fd00::/64","Size":80}]',
                    '[{"Base":"10.0.0.0/8","Size":7}]', '[{"Base":"invalid Prefix","Size":24}]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                prep.configured_ipv4_pools(raw)
        pools = prep.configured_ipv4_pools('[{"Base":"10.0.0.0/8","Size":24}]')
        with self.assertRaises(ValueError):
            prep.verify_request("10.201.250.0/29", PROJECT, (pools, set(), set()))
        cidr, _ = prep.verify_request("172.29.198.0/29", PROJECT, (pools, set(), set()))
        self.assertEqual(str(cidr), "172.29.198.0/29")

    def test_mock_inventory_never_dumps_container_metadata(self):
        commands = {
            ("info", "--format", "{{.Swarm.LocalNodeState}}"): "inactive",
            ("info", "--format", "{{json .DefaultAddressPools}}"):
                '[{"Base":"10.0.0.0/8","Size":24}]',
            ("network", "ls", "--format", "{{.ID}} {{.Name}}"): "f00000000000 old_bridge\n",
            ("network", "inspect", "--format", "{{json .IPAM.Config}}", "f00000000000"):
                '[{"Subnet": "172.17.0.0/16"}]',
            ("volume", "ls", "--format", "{{.Name}}"): "old_volume\n",
            ("ps", "-a", "--format", '{{.Names}} {{.Label "com.docker.compose.project"}}'):
                "old-container hs-bt-active\n",
            ("image", "ls", "-a", "--format", "{{.Repository}}:{{.Tag}}"): "old-image:local\n",
        }
        with (patch.object(prep, "local_daemon", return_value=("boot", 100, 7)) as verify,
              patch.object(prep, "docker", side_effect=lambda *args: commands[args]),
              patch.object(prep, "read_command", side_effect=[
                  '[{"dst":"default"},{"dst":"192.168.5.0/24"}]',
                  '[{"addr_info":[{"local":"10.1.0.2","prefixlen":24}]}]',
              ])):
            identity, (subnets, names, tags) = prep.inventory()
        self.assertEqual(identity, ("boot", 100, 7))
        self.assertEqual(verify.call_count, 2)
        expected = {"10.0.0.0/8", "10.1.0.0/24", "172.17.0.0/16", "192.168.5.0/24"}
        self.assertEqual({str(i) for i in subnets}, expected)
        self.assertEqual(names, {"old_bridge", "old_volume", "old-container", "hs-bt-active"})
        self.assertEqual(tags, {"old-image:local"})

    def test_snapshot_rejects_replacement_even_if_inventory_would_match(self):
        def replies(*args):
            if args == ("info", "--format", "{{.Swarm.LocalNodeState}}"):
                return "inactive"
            if args == ("info", "--format", "{{json .DefaultAddressPools}}"):
                return '[{"Base":"10.0.0.0/8","Size":24}]'
            if args[:2] == ("network", "ls"):
                return "f00000000000 bridge"
            if args[:2] == ("network", "inspect"):
                return "[]"
            return ""

        with (patch.object(prep, "local_daemon", side_effect=[("boot", 1, 7), ("boot", 1, 8)]),
              patch.object(prep, "docker", side_effect=replies),
              patch.object(prep, "read_command", side_effect=['[{"dst":"default"}]', '[{}]']),
              self.assertRaisesRegex(ValueError, "daemon changed during inventory")):
            prep.inventory()

    def test_real_compose_render_and_no_proxy_acl_weakening(self):
        cidr, proxy = prep.verify_request(SUBNET, PROJECT, OCCUPIED)
        with tempfile.TemporaryDirectory(prefix="hs-bt-test-", dir="/tmp") as directory:
            path = Path(directory)
            prep.package(path, PROJECT, cidr, proxy)
            original = (prep.ROOT / "deploy/egress/squid.conf").read_text()
            actual = (path / "squid.conf").read_text()
            self.assertIn(f"http_port {proxy}:3128", actual)
            self.assertIn(f"acl hookstride_worker src {cidr}", actual)

            def normalize(config):
                return re.sub(r"^(http_port |acl hookstride_worker src ).*", r"\1[masked]",
                              config, flags=re.M)

            self.assertEqual(normalize(original), normalize(actual))
            prep.validate_render(path, PROJECT, cidr, proxy, COMPOSE)
            file = path / "same-daemon.compose.yml"
            file.write_text(file.read_text().replace(f"{PROJECT}-go:local", "shared-go:local"))
            with self.assertRaises(ValueError):
                prep.validate_render(path, PROJECT, cidr, proxy, COMPOSE)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        COMPOSE = sys.argv[1:]
        sys.argv = sys.argv[:1]
    unittest.main()
