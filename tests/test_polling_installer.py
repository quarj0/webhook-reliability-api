import json
import runpy
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


class PollingInstallerTests(TestCase):
    def select(self, networks):
        installer = Path(__file__).resolve().parents[1] / "deploy/go-staging/install-polling.py"
        select = runpy.run_path(str(installer))["control_network"]
        services = [{"Id": key, "NetworkSettings": {"Networks": networks}}
                    for key in ("db", "go", "sync")]

        def inspect(*args):
            internal, label = networks[args[-1]]
            return json.dumps([{"Internal": internal, "Driver": "bridge",
                                "Labels": {"com.docker.compose.network": label},
                                "Containers": {item["Id"]: {} for item in services}}])

        with patch.dict(select.__globals__, run=inspect):
            return select(*services)

    def test_coolify_proxy_is_ignored(self):
        self.assertEqual(self.select({"proxy": (False, ""), "private": (True, "control-db")}),
                         "private")

    def test_single_private_unlabelled_bridge(self):
        self.assertEqual(self.select({"private": (True, "")}), "private")

    def test_unsafe_or_ambiguous_networks_are_rejected(self):
        for networks in ({}, {"proxy": (False, "control-db")}, {"other": (True, "worker-db")},
                         {"one": (True, ""), "two": (True, "")}):
            with self.subTest(networks=networks), self.assertRaises(SystemExit):
                self.select(networks)
