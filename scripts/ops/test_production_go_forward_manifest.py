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
    document = {
        "schema_version": 1, "profile": plan.PROFILE,
        "old_revision": "a" * 40, "candidate_revision": "b" * 40,
        "database": "hookstride", "target_id": "11000000-0000-4000-8000-000000000001",
        "pre_catalog_sha256": "c" * 64, "post_catalog_sha256": "d" * 64,
        "compatibility_proof_sha256": "e" * 64, "files": list(plan.FILES),
    }
    proof = {key: document[key] for key in (
        "schema_version", "profile", "old_revision", "candidate_revision", "database",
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
            {**manifest, "files": list(reversed(manifest["files"]))},
            {**manifest, "files": manifest["files"][:1]},
            {**manifest, "files": [{**manifest["files"][0], "source_sha256": "0" * 64},
                                   manifest["files"][1]]},
            {**manifest, "profile": "activate-arbitrary-grants"},
            {**manifest, "post_catalog_sha256": manifest["pre_catalog_sha256"]},
        ):
            with self.assertRaises(ValueError):
                plan.validate(change)
        self.assertFalse(host.supported_runtime_paths(plan.PATHS))
        self.assertTrue(host.supported_runtime_paths(plan.PATHS, go_manifest=manifest))
        self.assertFalse(host.supported_runtime_paths(
            {*plan.PATHS, "dataplane/arbitrary.sql"}, go_manifest=manifest,
        ))
        self.assertFalse(host.supported_runtime_paths(
            {next(iter(plan.PATHS))}, go_manifest=manifest,
        ))
        self.assertTrue(host.supported_runtime_paths({"dataplane/worker.go"}))

    def test_host_root_receipt_and_exact_new_git_tree(self):
        manifest, proof = fixture()
        tree = {row["path"]: ("blob", "100644", row["blob_sha"]) for row in plan.FILES}
        kwargs = {"active": {"revision": manifest["old_revision"]},
                  "candidate": {"revision": manifest["candidate_revision"]},
                  "changed": plan.PATHS, "old_tree": {}, "tree": tree}
        with TemporaryDirectory() as work:
            path, proof_path = Path(work) / "manifest", Path(work) / "proof"
            path.write_text(plan.canonical(manifest))
            proof_path.write_bytes(proof)
            for file in (path, proof_path):
                file.chmod(0o600)
            self.assertEqual(plan.load_host_manifest(path, proof_path, **kwargs), manifest)
            for change in (
                {**kwargs, "changed": {next(iter(plan.PATHS))}},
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
