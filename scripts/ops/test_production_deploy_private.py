import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from production_deploy_private import (
    MANAGED_LABEL,
    OPS_READER_CHECKS,
    OPS_READER_DSN,
    OPS_READER_FUNCTION_SHA256,
    OPS_READER_PROBE,
    OPS_READER_SQL_SHA256,
    OPS_READER_TARGET,
    REVIEWED_TESTING_BACKUP_MANIFEST,
    _env,
    _expansion_report,
    _host_settings,
    _ops_reader_environment,
    _ready,
    _runtime_flags,
    compatible,
    expand_candidate_schema,
    generation_environment,
    stage_private,
)
from production_deploy_shadow import DOMAIN, NETWORKS
from production_forward_manifest import canonical, manifest_digest

HOST_CONFIG = {
    "RestartPolicy": {"Name": "unless-stopped"}, "ReadonlyRootfs": True,
    "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "Memory": 512 * 1024 * 1024,
    "PidsLimit": 200, "OomKillDisable": None,
}


class OpsReaderProfileTests(unittest.TestCase):
    old = "a" * 40
    new = "b" * 40
    target = "033df557-2e64-4691-a2d6-32d58541b9df"
    dsn = (
        "postgresql://hookstride_ops_fleet_reader:synthetic-only@db.example:5432/hookstride"
        "?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt&channel_binding=require"
    )
    base = {"DATABASE_URL": "postgresql://schema:synthetic-old@db.example:5432/hookstride"}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.patch = patch("production_deploy_private.HOST_HOME", self.home)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def write_authority(self, **changes):
        proof = {
            "schema_version": 1, "old_revision": self.old, "candidate_revision": self.new,
            "database": "hookstride", "target_id": self.target,
            "reader_role": "hookstride_ops_fleet_reader", "sql_sha256": OPS_READER_SQL_SHA256,
            "function_definition_sha256": OPS_READER_FUNCTION_SHA256,
            "checks": dict.fromkeys(OPS_READER_CHECKS, True),
        }
        proof.update(changes.pop("proof", {}))
        raw = canonical(proof).encode()
        profile = {
            "schema_version": 1, "old_revision": self.old, "candidate_revision": self.new,
            "dsn": self.dsn, "target_id": self.target,
            "proof_sha256": hashlib.sha256(raw).hexdigest(),
        }
        profile.update(changes)
        for name, value in (
            ("reviewed-ops-reader.json", canonical(profile).encode()),
            ("reviewed-ops-reader-proof.json", raw),
        ):
            path = self.home / name
            path.write_bytes(value)
            path.chmod(0o600)

    def profile(self, *, values=None, old=None, new=None, background=False):
        return _ops_reader_environment(
            self.base if values is None else values, old or self.old, new or self.new,
            background=background,
        )

    def test_only_exact_initial_api_profile_and_no_rotation(self):
        self.assertEqual(self.profile(), self.base)
        self.write_authority()
        expected = {**self.base, OPS_READER_DSN: self.dsn, OPS_READER_TARGET: self.target}
        self.assertEqual(self.profile(), expected)
        self.assertEqual(self.profile(background=True), self.base)
        self.assertEqual(self.profile(new="c" * 40), self.base)
        self.assertEqual(self.profile(old=self.old, new=self.old), self.base)
        self.assertEqual(self.profile(values=expected, old=self.new, new="c" * 40), expected)
        self.write_authority(dsn=self.dsn.replace("synthetic-only", "different"))
        self.assertEqual(self.profile(values=expected), expected)
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.profile(values=expected, background=True)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.profile(values={**self.base, OPS_READER_DSN: self.dsn})

    def test_bad_role_endpoint_tls_proof_and_permissions_fail_closed(self):
        for dsn in (
            self.dsn.replace("hookstride_ops_fleet_reader", "hookstride_prod_go_publisher"),
            self.dsn.replace("db.example", "other.example"),
            self.dsn.replace(":5432", ":5433"),
            self.dsn.replace("/hookstride?", "/other?"),
            self.dsn.replace("verify-full", "require"),
            self.dsn.replace("/run/hookstride-db/ca.crt", "/other/ca.crt"),
            self.dsn + "&sslmode=verify-full",
            self.dsn + "&options=-crole%3Dschema",
            self.dsn.replace("synthetic-only", "bad%FF"),
        ):
            self.write_authority(dsn=dsn)
            with self.assertRaisesRegex(ValueError, "Untrusted reviewed Ops reader authority"):
                self.profile()
        for proof in (
            {"reader_role": "hookstride_prod_go_publisher"},
            {"target_id": "633df557-2e64-4691-a2d6-32d58541b9df"},
            {"sql_sha256": "0" * 64},
            {"function_definition_sha256": "0" * 64},
            {"checks": dict.fromkeys(OPS_READER_CHECKS, False)},
        ):
            self.write_authority(proof=proof)
            with self.assertRaisesRegex(ValueError, "Untrusted reviewed Ops reader authority"):
                self.profile()
        self.write_authority()
        with self.assertRaisesRegex(ValueError, "Untrusted reviewed Ops reader authority"):
            self.profile(values={**self.base, "PGHOSTADDR": "192.0.2.1"})
        path = self.home / "reviewed-ops-reader.json"
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "Untrusted reviewed Ops reader authority"):
            self.profile()


    def test_actual_private_staging_runs_read_only_reader_probe(self):
        self.write_authority()
        old_values = {
            **self.base,
            "HOOKSTRIDE_GO_DASHBOARD_ORIGIN":
                "http://hookstride-prod-managed-go-api-aaaaaaa:8088",
            "HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN":
                "http://hookstride-prod-managed-go-destination-probe-aaaaaaa:8088",
            "HOOKSTRIDE_GO_EVENT_API_ORIGIN": "https://api.hookstride.com",
            "HOOKSTRIDE_GO_INBOUND_ORIGIN": "https://api.hookstride.com/go",
        }
        expected = generation_environment(old_values, self.old, self.new)
        image = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64
        active = {"slot": "hookstride-prod-private-candidate-aaaaaaa", "revision": self.old}
        candidate = {"revision": self.new, "image": image}
        slot = "hookstride-prod-private-candidate-bbbbbbb"
        profiles = [
            {"Config": {"User": ""}, "HostConfig": HOST_CONFIG},
            {"Id": "imm", "RepoDigests": [image], "Config": {
                "Labels": {"org.opencontainers.image.revision": self.new}, "WorkingDir": "/app",
            }},
            {"Id": "isolated", "Image": "imm", "State": {"Running": True},
             "Config": {"User": "", "Labels": {MANAGED_LABEL: "true"}},
             "NetworkSettings": {"Networks": dict.fromkeys(NETWORKS | {"private"})},
             "HostConfig": HOST_CONFIG},
        ]
        with (
            patch("production_deploy_private._runtime_network"),
            patch("production_deploy_private._active_revision", side_effect=[self.old, self.new]),
            patch("production_deploy_private._inspect", side_effect=profiles),
            patch("production_deploy_private._profile",
                  side_effect=[(old_values, "/data/ca.crt"), (expected, "/data/ca.crt")]),
            patch("production_deploy_private._ready") as ready,
            patch("production_deploy_private._docker", return_value=b"isolated") as docker,
        ):
            stage_private(active, candidate, slot, private_network="private")
        ready.assert_called_once_with(slot, runtime=True)
        docker.assert_called_with(
            ["exec", slot, "python", "manage.py", "shell", "-c", OPS_READER_PROBE], 12,
        )
        self.assertFalse(any(self.dsn in " ".join(call.args[0]) for call in docker.call_args_list))
        self.assertEqual(
            [call.args[0][0] for call in docker.call_args_list], ["pull", "ps", "exec"],
        )


class PrivateRuntimeTests(unittest.TestCase):
    def test_environment_does_not_admit_multiline_or_duplicate_settings(self):
        self.assertEqual(_env(["OK=a=b", "EMPTY="]), {"OK": "a=b", "EMPTY": ""})
        for invalid in (["A=a", "A=b"], ["A=line\nnext"], ["A=line\rnext"], ["A"], ["FOO BAR=x"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _env(invalid)

    def test_runtime_dns_is_preserved_without_equating_explicit_resolvers(self):
        self.assertEqual(_host_settings({"Dns": None}), _host_settings({"Dns": []}))
        explicit = {"Dns": ["192.0.2.53", "198.51.100.53"]}
        self.assertEqual(_runtime_flags(explicit), ["--dns=192.0.2.53", "--dns=198.51.100.53"])
        self.assertNotEqual(_host_settings(explicit), _host_settings({"Dns": []}))
        self.assertNotEqual(
            _host_settings(explicit),
            _host_settings({"Dns": list(reversed(explicit["Dns"]))}),
        )
        self.assertEqual(_runtime_flags({"Dns": None}), [])

    def test_readiness_probe_never_submits_a_delivery(self):
        with patch("production_deploy_private._docker") as command:
            _ready("candidate")
        args = command.call_args.args[0]
        self.assertEqual(args[:4], ["exec", "candidate", "python", "-c"])
        program = args[4]
        self.assertIn(DOMAIN, program)
        self.assertIn("checks.get(\"database\") is True", program)
        self.assertIn("checks.get(\"cache\") is True", program)
        self.assertIn('get("/api/v1/events/")[0] == 401', program)
        self.assertNotIn("POST", program)

    def test_runtime_readiness_uses_control_v2(self):
        with patch("production_deploy_private._docker") as command:
            _ready("candidate", runtime=True)
        program = command.call_args.args[0][4]
        self.assertIn('get("/control/v2/me/")[0] == 401', program)
        self.assertNotIn("/api/v1/events/", program)

    def test_generation_origins_are_exact_and_preserve_credentials(self):
        values = {
            "HOOKSTRIDE_GO_DASHBOARD_ORIGIN": "http://hookstride-prod-managed-go-api-aaaaaaa:8088",
            "HOOKSTRIDE_GO_EVENT_API_ORIGIN": "https://api.hookstride.com",
            "HOOKSTRIDE_GO_INBOUND_ORIGIN": "https://api.hookstride.com/go",
            "HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN":
                "http://hookstride-prod-managed-go-destination-probe-aaaaaaa:8088",
            "DATABASE_URL": "private fixture",
        }
        result = generation_environment(values, "a" * 40, "b" * 40)
        self.assertEqual(result["DATABASE_URL"], values["DATABASE_URL"])
        self.assertEqual(result["HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN"],
                         "http://hookstride-prod-managed-go-destination-probe-bbbbbbb:8088")
        self.assertEqual(result["HOOKSTRIDE_GO_EVENT_API_ORIGIN"], "https://api.hookstride.com")
        self.assertEqual(result["HOOKSTRIDE_GO_INBOUND_ORIGIN"], "https://api.hookstride.com/go")
        for unexpected in ("", "https://example.invalid", "http://shared-go:8088"):
            with self.assertRaisesRegex(ValueError, "production HTTPS edge"):
                generation_environment(
                    {**values, "HOOKSTRIDE_GO_EVENT_API_ORIGIN": unexpected},
                    "a" * 40, "b" * 40,
                )
            with self.assertRaisesRegex(ValueError, "commissioned generation"):
                generation_environment(
                    {**values, "HOOKSTRIDE_GO_DASHBOARD_ORIGIN": unexpected},
                    "a" * 40, "b" * 40,
                )

    def test_background_keeps_unconfigured_origins_unconfigured(self):
        values = {"DATABASE_URL": "fixture", "HOOKSTRIDE_GO_DASHBOARD_ORIGIN": ""}
        self.assertEqual(
            generation_environment(values, "a" * 40, "b" * 40, background=True), values,
        )
        with self.assertRaises(ValueError):
            generation_environment(values, "a" * 40, "b" * 40)

    def test_runtime_compatibility_refuses_stale_candidate_origin(self):
        old = {
            "HOOKSTRIDE_GO_DASHBOARD_ORIGIN": "http://hookstride-prod-managed-go-api-aaaaaaa:8088",
            "HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN":
                "http://hookstride-prod-managed-go-destination-probe-aaaaaaa:8088",
            "HOOKSTRIDE_GO_EVENT_API_ORIGIN": "https://api.hookstride.com",
        }
        with (
            patch("production_deploy_private._active_revision", side_effect=["a" * 40, "b" * 40]),
            patch("production_deploy_private._inspect"),
            patch("production_deploy_private._profile", side_effect=[(old, "ca"), (old, "ca")]),
            patch("production_deploy_private._docker") as docker,
        ):
            self.assertFalse(compatible(
                {"slot": "old", "revision": "a" * 40}, {"revision": "b" * 40}, "new",
                private_network="private",
            ))
        docker.assert_not_called()

    def test_exact_approved_backup_report_only_accepts_true_extension(self):
        manifest = {"database": "fixture"}
        payload = {"database": "fixture", "migrations": [["ingress", "0011_fixture"]]}
        fingerprint = {**payload, "reviewed_manifest_sha256": REVIEWED_TESTING_BACKUP_MANIFEST}
        def report(value):
            return canonical({**payload, "applied": False, "plan_sha256":
                              hashlib.sha256(canonical(value).encode()).hexdigest()}).encode()
        with patch("production_deploy_private.manifest_digest",
                   return_value=REVIEWED_TESTING_BACKUP_MANIFEST):
            good = report({**fingerprint, "testing_backup_default": True})
            self.assertEqual(_expansion_report(good, "fixture", applied=False,
                                               reviewed_manifest=manifest), json.loads(good))
            for other in (fingerprint, {**fingerprint, "testing_backup_default": False},
                          {**fingerprint, "testing_backup_default": "true"}):
                with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
                    _expansion_report(report(other), "fixture", applied=False,
                                      reviewed_manifest=manifest)
        with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
            _expansion_report(good, "fixture", applied=False, reviewed_manifest=manifest)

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
    @patch("production_deploy_private._active_revision", side_effect=["a" * 40, "b" * 40])
    @patch("production_deploy_private._docker")
    def test_stages_pinned_private_runtime_without_changing_routes(
        self, docker, active_revision, inspect, profile, ready,
    ):
        image = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64
        active = {"slot": "hookstride-prod-private-candidate-aaaaaaa", "revision": "a" * 40}
        candidate = {"revision": "b" * 40, "image": image}
        slot = "hookstride-prod-private-candidate-bbbbbbb"
        inspect.side_effect = [
            {"Config": {"User": "app"}, "HostConfig": HOST_CONFIG},
            {"Id": "imm", "RepoDigests": [image], "Config": {
                "Labels": {"org.opencontainers.image.revision": "b" * 40},
                "User": "app", "WorkingDir": "/app",
            }},
            {"Id": "isolated", "Image": "imm",
             "Config": {"User": "app", "Labels": {MANAGED_LABEL: "true"}},
             "NetworkSettings": {"Networks": {"coolify": {}}}, "State": {"Running": False},
             "HostConfig": {**HOST_CONFIG, "OomKillDisable": False}},
        ]

        def command(args, limit=30, fds=()):
            if args[0] == "create":
                self.assertNotIn("secret", " ".join(args))
                self.assertEqual(os.pread(fds[0], 100, 0), b"A=secret\n")
                self.assertIn("traefik.enable=false", args)
                for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                             "--memory=536870912", "--pids-limit=200"):
                    self.assertIn(flag, args)
                self.assertNotIn("--publish", args)
                self.assertNotIn("-p", args)
                self.assertIn(image, args)
            return b""

        docker.side_effect = command
        stage_private(active, candidate, slot)
        steps = [hit.args[0][0] for hit in docker.call_args_list]
        self.assertEqual(steps, ["pull", "ps", "create", "network", "network", "start"])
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
            {"Config": {"User": "app"}, "HostConfig": HOST_CONFIG},
            {"RepoDigests": [image], "Config": {
                "Labels": {"org.opencontainers.image.revision": "e" * 40},
            }},
        ]
        with self.assertRaises(ValueError):
            stage_private(active, {"revision": "b" * 40, "image": image},
                          "hookstride-prod-private-candidate-bbbbbbb")
        docker.assert_called_once_with(["pull", image], 180)

    @patch("production_deploy_private._ready")
    @patch("production_deploy_private._profile", return_value=({"A": "secret"}, "/data/ca.crt"))
    @patch("production_deploy_private._inspect")
    @patch("production_deploy_private._active_revision", side_effect=["a" * 40, "b" * 40])
    @patch("production_deploy_private._docker", return_value=b"isolated\n")
    def test_reuses_matching_started_candidate(self, docker, revision, inspect, profile, ready):
        image = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "d" * 64
        active = {"slot": "hookstride-prod-private-candidate-aaaaaaa", "revision": "a" * 40}
        slot = "hookstride-prod-private-candidate-bbbbbbb"
        profiles = [
            {"Config": {"User": ""}, "HostConfig": HOST_CONFIG},
            {"Id": "imm", "RepoDigests": [image], "Config": {
                "Labels": {"org.opencontainers.image.revision": "b" * 40},
                "WorkingDir": "/app",
            }},
            {"Id": "isolated", "Image": "imm", "State": {"Running": True},
             "Config": {"User": "", "Labels": {MANAGED_LABEL: "true"}},
             "NetworkSettings": {"Networks": dict.fromkeys(NETWORKS)},
             "HostConfig": HOST_CONFIG},
        ]
        inspect.side_effect = profiles
        stage_private(active, {"revision": "b" * 40, "image": image}, slot)
        self.assertEqual([call.args[0][0] for call in docker.call_args_list], ["pull", "ps"])
        ready.assert_called_once_with(slot)

        revision.side_effect = ["a" * 40]
        docker.reset_mock()
        ready.reset_mock()
        profiles[-1]["HostConfig"] = {**HOST_CONFIG, "Memory": 0}
        inspect.side_effect = profiles
        with self.assertRaisesRegex(RuntimeError, "faithfully match"):
            stage_private(active, {"revision": "b" * 40, "image": image}, slot)
        self.assertEqual([call.args[0][0] for call in docker.call_args_list], ["pull", "ps"])
        ready.assert_not_called()


    @patch("production_deploy_private._ready")
    @patch("production_deploy_private._active_revision", side_effect=["old", "new", "new"])
    @patch("production_deploy_private._docker")
    def test_schema_expansion_is_bound_to_inspected_plan(self, docker, revision, ready):
        active = {"slot": "old", "revision": "old"}
        candidate = {"revision": "new"}
        migrations = [["controlplane", "9999_fixture"]]

        def report(items, applied=False):
            payload = {"database": "fixture", "migrations": items}
            digest = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            return json.dumps({**payload, "plan_sha256": digest, "applied": applied}).encode()

        docker.side_effect = [
            b"", b"fixture", report(migrations), report(migrations, True), report([]), b"",
        ]
        expand_candidate_schema(
            active, candidate, "new", fresh=lambda: True,
            allowed_migrations={("controlplane", "9999_fixture")},
        )
        calls = [call.args[0] for call in docker.call_args_list]
        self.assertEqual(calls[3][-2:], [
            "--apply-plan", json.loads(report(migrations))["plan_sha256"],
        ])
        self.assertEqual(ready.call_count, 2)

    @patch("production_deploy_private._ready")
    @patch("production_deploy_private._active_revision", side_effect=["old", "new", "new"])
    @patch("production_deploy_private._docker")
    def test_reviewed_manifest_is_bound_to_inspection_apply_and_final_check(
        self, docker, revision, ready,
    ):
        migrations = [["controlplane", "9999_fixture"]]
        manifest = {"database": "fixture", "synthetic_review": True}

        def report(items, applied=False):
            payload = {"database": "fixture", "migrations": items}
            fingerprint = manifest_digest(manifest)
            digest = hashlib.sha256(canonical({
                **payload, "reviewed_manifest_sha256": fingerprint,
            }).encode()).hexdigest()
            return json.dumps({**payload, "plan_sha256": digest, "applied": applied}).encode()

        docker.side_effect = [
            b"", b"fixture", report(migrations), report(migrations, True), report([]), b"",
        ]
        expand_candidate_schema(
            {"slot": "old", "revision": "old"}, {"revision": "new"}, "new",
            fresh=lambda: True, allowed_migrations={("controlplane", "9999_fixture")},
            reviewed_manifest=manifest,
        )
        calls = [call.args[0] for call in docker.call_args_list]
        for args in (calls[2], calls[3], calls[4]):
            idx = args.index("--reviewed-forward-manifest")
            self.assertEqual(args[idx + 1], canonical(manifest))
        self.assertEqual(calls[3][-1], json.loads(report(migrations))["plan_sha256"])

    @patch("production_deploy_private._ready")
    @patch("production_deploy_private._active_revision", side_effect=["old", "new"])
    @patch("production_deploy_private._docker")
    def test_changed_candidate_refuses_before_database_access(self, docker, revision, ready):
        with self.assertRaisesRegex(RuntimeError, "Candidate changed"):
            expand_candidate_schema(
                {"slot": "old", "revision": "old"}, {"revision": "new"}, "new",
                fresh=lambda: False, allowed_migrations=set(),
            )
        docker.assert_not_called()
