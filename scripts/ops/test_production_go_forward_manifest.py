"""Owner-authority and classifier regression; no Docker or live database."""
import copy
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import production_full_stack_host as host
import production_go_forward_manifest as plan


def fixture():
    entries = [
        {"path": "dataplane/production_timing_history_v2_draft.sql",
         "blob_sha": "1"*40, "source_sha256": "2"*64},
        {"path": "dataplane/production_delivery_security_posture_draft.sql",
         "blob_sha": "3"*40, "source_sha256": "4"*64},
    ]
    command = {"path": plan.COMMAND_PATH, "blob_sha": "5"*40, "source_sha256": "6"*64}
    document = {
        "schema_version": 2, "profile": "dormant-timing-posture-v1",
        "role_profile": "exact-restricted-runtime-v1", "runtime_roles": plan.ROLES,
        "api_before": ["hookstride_data.api_event_stats(bytea)"],
        "api_after": ["hookstride_data.api_event_stats(bytea)"],
        "semantic_contract_sha256": "9"*64, "candidate_command": command,
        "old_revision": "a" * 40, "candidate_revision": "b" * 40,
        "database": "hookstride", "target_id": "11000000-0000-4000-8000-000000000001",
        "pre_catalog_sha256": "c" * 64, "post_catalog_sha256": "d" * 64,
        "compatibility_proof_sha256": "e" * 64, "files": entries,
    }
    proof = {key: document[key] for key in (
        "schema_version", "profile", "role_profile", "runtime_roles", "api_before", "api_after",
        "semantic_contract_sha256", "candidate_command",
        "old_revision", "candidate_revision", "database",
        "target_id", "pre_catalog_sha256", "post_catalog_sha256",
    )}
    proof.update(files_sha256=plan.digest(document["files"]), rehearsal_receipts=["f" * 64])
    raw = plan.canonical(proof).encode()
    document["compatibility_proof_sha256"] = hashlib.sha256(raw).hexdigest()
    return document, raw


class GoForwardManifestTests(TestCase):
    def test_exact_files_order_and_no_generic_sql(self):
        manifest, _ = fixture()
        self.assertEqual(plan.decode(plan.canonical(manifest)), manifest)
        for change in (
            {**manifest, "files": [manifest["files"][0],manifest["files"][0]]},
            {**manifest, "files": [{**manifest["files"][0], "path": "arbitrary.sql"}]},
            {**manifest, "profile": "../arbitrary"},
            {**manifest, "runtime_roles": [*plan.ROLES,"unexpected-admin"]},
            {**manifest, "api_after": ["untrusted_function()"]},
            {**manifest, "post_catalog_sha256": manifest["pre_catalog_sha256"]},
        ):
            with self.assertRaises(ValueError):
                plan.validate(change)
        paths = {item['path'] for item in manifest['files']}
        self.assertFalse(host.supported_runtime_paths(paths))
        self.assertTrue(host.supported_runtime_paths(paths, go_manifest=manifest))
        self.assertFalse(host.supported_runtime_paths(
            {*paths, "dataplane/arbitrary.sql"}, go_manifest=manifest,
        ))
        self.assertFalse(host.supported_runtime_paths(
            {next(iter(paths))}, go_manifest=manifest,
        ))
        self.assertTrue(host.supported_runtime_paths({"dataplane/worker.go"}))

    def test_host_root_receipt_and_exact_new_git_tree(self):
        manifest, proof = fixture()
        paths = {entry["path"] for entry in manifest["files"]}
        tree = {row["path"]: ("blob", "100644", row["blob_sha"])
                for row in [*manifest["files"],manifest["candidate_command"]]}
        kwargs = {"active": {"revision": manifest["old_revision"]},
                  "candidate": {"revision": manifest["candidate_revision"]},
                  "changed": paths, "old_tree": {}, "tree": tree}
        with TemporaryDirectory() as work:
            path, proof_path = Path(work) / "manifest", Path(work) / "proof"
            path.write_text(plan.canonical(manifest))
            proof_path.write_bytes(proof)
            for file in (path, proof_path):
                file.chmod(0o600)
            self.assertEqual(plan.load_host_manifest(path, proof_path, **kwargs), manifest)
            # A syntactically future owner envelope does not self-authorize: the
            # matching actual protected proof cannot be reused across profiles.
            future = {**manifest, "profile": "future-reviewed-v2"}
            path.write_text(plan.canonical(future))
            with self.assertRaises(ValueError):
                plan.load_host_manifest(path, proof_path, **kwargs)
            path.write_text(plan.canonical(manifest))
            for change in (
                {**kwargs, "tree": {**tree, plan.COMMAND_PATH: ("blob", "100644", "9"*40)}},
                {**kwargs, "changed": {next(iter(paths))}},
                {**kwargs, "old_tree": tree},
                {**kwargs, "tree": {}},
                {**kwargs, "candidate": {"revision": "0" * 40}},
            ):
                with self.assertRaises(ValueError):
                    plan.load_host_manifest(path, proof_path, **change)
            proof_path.write_bytes(proof + b" ")
            with self.assertRaises(ValueError):
                plan.load_host_manifest(path, proof_path, **kwargs)
            proof_path.write_bytes(proof)
            proof_path.chmod(0o644)
            with self.assertRaises(ValueError):
                plan.load_host_manifest(path, proof_path, **kwargs)
            proof_path.chmod(0o600)
            link = Path(work) / "link"
            os.link(proof_path, link)
            with self.assertRaises(ValueError):
                plan.load_host_manifest(path, proof_path, **kwargs)
            link.unlink()
            link.symlink_to(proof_path)
            with self.assertRaises(OSError):
                plan.load_host_manifest(path, link, **kwargs)

    def test_exact_host_commands_and_read_only_recovery(self):
        manifest, _ = fixture()
        active = {"slot": "old", "revision": manifest["old_revision"]}
        candidate = {"revision": manifest["candidate_revision"]}
        pending = {"database": manifest["database"], "target_id": manifest["target_id"],
                   "manifest_sha256": plan.digest(manifest),
                   "catalog_sha256": manifest["pre_catalog_sha256"], "state": "pending"}
        installed = {**pending, "catalog_sha256": manifest["post_catalog_sha256"],
                     "state": "installed"}
        args = {"fresh": lambda: True, "private_network": "private", "manifest": manifest}
        def revision(slot, **_):
            return active["revision"] if slot == "old" else candidate["revision"]
        with patch.object(host, "_active_revision", side_effect=revision), patch.object(
            host, "_docker", side_effect=[json.dumps(pending), json.dumps(installed),
                                          json.dumps(installed)],
        ) as docker:
            host.expand_candidate_go_schema(active, candidate, "new", **args)
            self.assertEqual(docker.call_count, 3)
            self.assertEqual(docker.call_args_list[1].args[0][-2:],
                             ["--apply-manifest", plan.digest(manifest)])
        with patch.object(host, "_active_revision", side_effect=revision), patch.object(
            host, "_docker", side_effect=[json.dumps(installed), json.dumps(installed)],
        ) as docker:
            host.expand_candidate_go_schema(active, candidate, "new", **args)
            self.assertEqual(docker.call_count, 2)
            self.assertTrue(all("--apply-manifest" not in call.args[0]
                                for call in docker.call_args_list))
        malformed = copy.deepcopy(pending)
        malformed["target_id"] = "0" * 36
        with patch.object(host, "_active_revision", side_effect=revision), patch.object(
            host, "_docker", return_value=json.dumps(malformed),
        ) as docker, self.assertRaises(ValueError):
            host.expand_candidate_go_schema(active, candidate, "new", **args)
        self.assertEqual(docker.call_count, 1)
