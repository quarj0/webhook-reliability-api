import io
import json
import runpy
import subprocess
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch


class PollingInstallerTests(TestCase):
    def select(self, networks):
        installer = Path(__file__).resolve().parents[1] / "deploy/go-staging/install-polling.py"
        select = runpy.run_path(str(installer))["control_network"]
        services = [
            {"Id": key, "NetworkSettings": {"Networks": networks}} for key in ("db", "go", "sync")
        ]

        def inspect(*args):
            internal, label = networks[args[-1]]
            return json.dumps(
                [
                    {
                        "Internal": internal,
                        "Driver": "bridge",
                        "Labels": {"com.docker.compose.network": label},
                        "Containers": {item["Id"]: {} for item in services},
                    }
                ]
            )

        with patch.dict(select.__globals__, run=inspect):
            return select(*services)

    def test_coolify_proxy_is_ignored(self):
        self.assertEqual(
            self.select({"proxy": (False, ""), "private": (True, "control-db")}), "private"
        )

    def test_single_private_unlabelled_bridge(self):
        self.assertEqual(self.select({"private": (True, "")}), "private")

    def test_unsafe_or_ambiguous_networks_are_rejected(self):
        for networks in (
            {},
            {"proxy": (False, "control-db")},
            {"other": (True, "worker-db")},
            {"one": (True, ""), "two": (True, "")},
        ):
            with self.subTest(networks=networks), self.assertRaises(SystemExit):
                self.select(networks)

    def test_publisher_can_resolve_functions_without_replay_install(self):
        directory = Path(__file__).resolve().parents[1] / "deploy/go-staging"
        renderer = directory / "render-polling-role-install.sh"
        sql = subprocess.check_output(
            ["bash", str(renderer), "11111111-1111-1111-1111-111111111111"],
            text=True,
        )
        self.assertIn(
            "GRANT USAGE ON SCHEMA hookstride_data TO hookstride_go_fleet_publisher;", sql
        )
        self.assertIn(
            "GRANT EXECUTE ON FUNCTION hookstride_data.polling_publisher_ready(uuid)", sql
        )

    def test_install_progress_never_emits_credentials(self):
        installer = Path(__file__).resolve().parents[1] / "deploy/go-staging/install-polling.py"
        install = runpy.run_path(str(installer))["install"]
        target = "11111111-1111-1111-1111-111111111111"
        secret = "synthetic-credential-not-for-logs"
        publisher = "hookstride_go_fleet_publisher"
        records = {name: {"Id": name, "Image": "synthetic-image"} for name in
                   ("postgres", "go", "sync", "django")}
        environment = {
            "HOOKSTRIDE_GO_FLEET_TARGET_ID": target,
            "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN": publisher,
            "HOOKSTRIDE_GO_STAGING_REPLAY_PUBLISHER_DSN": (
                f"postgresql://{publisher}:{secret}@postgres:5432/hookstride_go_staging"
            ),
        }
        calls = []

        def run(*args, data="", optional=False):
            calls.append((args, data))
            self.assertNotIn(secret, " ".join(args))
            if args[:3] == ("docker", "network", "inspect"):
                return json.dumps([{"Internal": True, "Containers": {
                    "postgres": {}, "django": {},
                }}])
            if "psql" in args:
                if "SELECT id FROM" in data:
                    return target
                if "pg_get_userbyid" in data:
                    return "t"
                if data == "SHOW ssl":
                    return "on"
                if data == "SHOW ssl_cert_file":
                    return "polling-server.crt"
                if "pg_authid" in data:
                    return "t" if publisher in data else ""
                return ""
            if args[:2] == ("docker", "run"):
                return "t" if "PGPASSWORD" in args[-1] else ""
            return ""

        output = io.StringIO()
        options = SimpleNamespace(apply=True, **{name: name for name in records})
        with (
            patch.dict(install.__globals__, run=run,
                       inspect=lambda name, service: records[name],
                       env=lambda record, key: environment.get(key, ""),
                       volume=lambda record: record["Id"],
                       control_network=lambda *records: "private"),
            redirect_stdout(output),
            patch("secrets.token_hex", return_value=secret),
        ):
            install(options)
        self.assertIn("Provisioning restricted polling login.", output.getvalue())
        self.assertIn("Verifying restricted polling login over TLS.", output.getvalue())
        self.assertNotIn(secret, output.getvalue())
        self.assertNotIn("postgresql://", output.getvalue())
        self.assertTrue(any(secret in data for _, data in calls))
