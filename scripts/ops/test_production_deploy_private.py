import os
import unittest
from unittest.mock import patch

from production_deploy_private import _env, _ready, compatible, stage_private
from production_deploy_shadow import DOMAIN


class PrivateRuntimeTests(unittest.TestCase):
    def test_environment_does_not_admit_multiline_or_duplicate_settings(self):
        self.assertEqual(_env(["OK=a=b", "EMPTY="]), {"OK": "a=b", "EMPTY": ""})
        for invalid in (["A=a", "A=b"], ["A=line\nnext"], ["A=line\rnext"], ["A"], ["FOO BAR=x"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _env(invalid)

    def test_readiness_probe_never_submits_a_delivery(self):
        with patch("production_deploy_private._docker") as command:
            _ready("candidate")
        args = command.call_args.args[0]
        self.assertEqual(args[:4], ["exec", "candidate", "python", "-c"])
        program = args[4]
        self.assertIn(DOMAIN, program)
        self.assertIn("checks.get(\"database\") is True", program)
        self.assertIn("checks.get(\"cache\") is True", program)
        self.assertIn("exc.code == 401", program)
        self.assertNotIn("POST", program)

    @patch("production_deploy_private._docker")
    @patch("production_deploy_private._ready")
    @patch("production_deploy_private._active_revision", side_effect=["old", "new"])
    def test_compatibility_checks_both_schema_versions(self, inspect, ready, docker):
        self.assertTrue(compatible({"slot": "old", "revision": "old"},
                                   {"revision": "new"}, "new"))
        for call, slot in zip(docker.call_args_list, ("old", "new"), strict=True):
            self.assertEqual(call.args[0][:6],
                             ["exec", slot, "python", "manage.py", "migrate", "--check"])

    @patch("production_deploy_private._docker")
    @patch("production_deploy_private._active_revision", return_value="other")
    def test_revision_mismatch_blocks_before_schema_check(self, inspect, docker):
        self.assertFalse(compatible({"slot": "old", "revision": "old"},
                                    {"revision": "new"}, "new"))
        docker.assert_not_called()

    @patch("production_deploy_private._ready")
    @patch("production_deploy_private._profile", return_value=({"A": "secret"}, "/data/ca.crt"))
    @patch("production_deploy_private._inspect")
    @patch("production_deploy_private._active_revision", return_value="a" * 40)
    @patch("production_deploy_private._docker")
    def test_stages_pinned_private_runtime_without_changing_routes(
        self, docker, active_revision, inspect, profile, ready,
    ):
        image = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64
        active = {"slot": "hookstride-prod-private-candidate-aaaaaaa", "revision": "a" * 40}
        candidate = {"revision": "b" * 40, "image": image}
        slot = "hookstride-prod-private-candidate-bbbbbbb"
        inspect.side_effect = [
            {"Config": {"User": "app"}},
            {"Id": "imm", "RepoDigests": [image], "Config": {
                "Labels": {"org.opencontainers.image.revision": "b" * 40},
                "User": "app", "WorkingDir": "/app",
            }},
            {"Id": "isolated", "Image": "imm",
             "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}}},
        ]

        def command(args, limit=30, fds=()):
            if args[0] == "create":
                self.assertNotIn("secret", " ".join(args))
                self.assertEqual(os.pread(fds[0], 100, 0), b"A=secret\n")
                self.assertIn("traefik.enable=false", args)
                self.assertNotIn("--publish", args)
                self.assertNotIn("-p", args)
                self.assertIn(image, args)

        docker.side_effect = command
        stage_private(active, candidate, slot)
        steps = [hit.args[0][0] for hit in docker.call_args_list]
        self.assertEqual(steps, ["pull", "create", "network", "network", "start"])
        docker.assert_called_with(["start", "isolated"])
        ready.assert_called_once_with(slot)

    @patch("production_deploy_private._profile", return_value=({}, "/data/ca.crt"))
    @patch("production_deploy_private._inspect")
    @patch("production_deploy_private._active_revision", return_value="a" * 40)
    @patch("production_deploy_private._docker")
    def test_revision_mismatch_refuses_before_creating_any_container(
        self, docker, active_revision, inspect, profile,
    ):
        active = {"slot": "hookstride-prod-private-candidate-aaaaaaa", "revision": "a" * 40}
        image = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64
        inspect.side_effect = [
            {"Config": {"User": "app"}},
            {"RepoDigests": [image], "Config": {
                "Labels": {"org.opencontainers.image.revision": "e" * 40},
            }},
        ]
        with self.assertRaises(ValueError):
            stage_private(active, {"revision": "b" * 40, "image": image},
                          "hookstride-prod-private-candidate-bbbbbbb")
        docker.assert_called_once_with(["pull", image], 180)
