"""System-Python host audit compatibility; standard library only."""

import importlib
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


class HostCompatibility(unittest.TestCase):
    def test_exact_transitive_imports(self):
        sys.path.insert(0, str(ROOT / "scripts" / "ops"))
        sys.path.insert(0, str(ROOT / "release-control"))
        modules = (
            "trusted_host_observation",
            "production_legacy_receipt_audit",
            "production_deploy_shadow",
            "production_route_transaction",
            "production_receipt_r2",
            "verify_production_candidate",
        )
        for name in modules:
            importlib.import_module(name)
        for module in list(sys.modules.values()):
            filename = getattr(module, "__file__", None)
            if filename and str(ROOT) in filename and filename.endswith(".py"):
                path = Path(filename)
                compile(path.read_bytes(), str(path), "exec")

    def test_isolated_command_entrypoint_and_refusal(self):
        path = ROOT / "release-control/trusted_host_observation.py"
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(path), "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("--confirm", result.stdout)
        refused = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(path),
                "--reviewed-source-revision",
                "1" * 40,
                "--confirm",
                "not-approved",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(refused.returncode, 1)
        self.assertIn("audit refused; no host changes made", refused.stderr)

    def test_synthetic_observation_system_python(self):
        sys.path.insert(0, str(ROOT / "release-control"))
        h = importlib.import_module("trusted_host_observation")
        source = "1" * 40
        config = {key: "synthetic-read-fixture" for key in h.REQUIRED}

        class GitHub:
            def __init__(self, token):
                self.token = token

            def metadata(self, path):
                self.assert_path = path
                return {"object": {"sha": source}}

        class Bucket:
            def __init__(self, *args):
                if args[-1] != "READ":
                    raise AssertionError("Unexpected writer")

        with (
            patch.dict(
                sys.modules,
                {
                    "verify_production_candidate": SimpleNamespace(GitHub=GitHub),
                    "production_receipt_r2": SimpleNamespace(ReleaseBucket=Bucket),
                    "production_legacy_receipt_audit": SimpleNamespace(
                        audit=lambda *_: {"image": h.IMAGE, "revision": h.LEGACY}
                    ),
                },
            ),
            patch.object(h, "serving_observation", return_value={"serving_manifest": h.MANIFEST}),
        ):
            result = h.observe(source, config)
        self.assertIs(result["evidence"]["deployment_authorized"], False)
        self.assertNotIn("synthetic-read-fixture", str(result))


if __name__ == "__main__":
    unittest.main()
