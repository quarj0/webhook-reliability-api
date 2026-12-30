import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from production_forward_manifest import decode, load_host_manifest, manifest_digest

OLD = "a" * 40
NEW = "b" * 40
BLOB = "c" * 40
SOURCE = "d" * 64
NAME = ("ingress", "0016_reviewed_fixture")


class ForwardManifestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.path = root / "manifest.json"
        self.proof = root / "proof.json"
        entries = [{
            "app": NAME[0], "name": NAME[1], "blob_sha": BLOB,
            "source_sha256": SOURCE, "operations": ["CreateModel", "RunPython"],
        }]
        self.value = {
            "schema_version": 1,
            "old_revision": OLD,
            "candidate_revision": NEW,
            "database": "hookstride",
            "compatibility_proof_sha256": "0" * 64,
            "migrations": entries,
        }
        self.proof_value = {
            "schema_version": 1, "old_revision": OLD, "candidate_revision": NEW,
            "database": "hookstride", "migration_entries_sha256": manifest_digest(entries),
            "rehearsal_receipts": ["f" * 64],
        }
        self.save_proof()
        self.tree = {f"apps/{NAME[0]}/migrations/{NAME[1]}.py": ("blob", "100644", BLOB)}
        self.save()

    def save_proof(self):
        proof = json.dumps(self.proof_value).encode()
        self.proof.write_bytes(proof)
        self.proof.chmod(0o600)
        self.value["compatibility_proof_sha256"] = hashlib.sha256(proof).hexdigest()

    def save(self):
        self.path.write_text(json.dumps(self.value))
        self.path.chmod(0o600)

    def load(self, *, old=OLD, candidate=NEW, allowed=None):
        return load_host_manifest(
            self.path, self.proof, active={"revision": old}, candidate={"revision": candidate},
            allowed_migrations={NAME} if allowed is None else allowed,
            tree_loader=lambda: self.tree,
        )

    def test_exact_manifest_requires_protected_evidence_and_new_blob(self):
        self.assertEqual(self.load(), self.value)
        self.assertIsNone(self.load(candidate="e" * 40))
        with self.assertRaises(ValueError):
            self.load(old="e" * 40)
        with self.assertRaises(ValueError):
            self.load(allowed=set())
        self.tree[next(iter(self.tree))] = ("blob", "100644", "e" * 40)
        with self.assertRaises(ValueError):
            self.load()
        self.tree[next(iter(self.tree))] = ("blob", "100644", BLOB)
        self.proof.write_text("changed evidence")
        with self.assertRaises(ValueError):
            self.load()
        self.proof_value["candidate_revision"] = "e" * 40
        self.save_proof()
        self.save()
        with self.assertRaises(ValueError):
            self.load()

    def test_unsafe_authority_files_and_wildcards_refused(self):
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.load()
        self.path.chmod(0o600)
        self.value["migrations"][0]["operations"] = ["RunSQL"]
        self.save()
        with self.assertRaises(ValueError):
            self.load()
        self.value["migrations"][0]["operations"] = ["RunPython"]
        self.value["migrations"].append(self.value["migrations"][0])
        with self.assertRaises(ValueError):
            decode(json.dumps(self.value))

    def test_operation_and_source_pin_are_bound(self):
        original = manifest_digest(self.value)
        self.value["migrations"][0]["source_sha256"] = "e" * 64
        self.assertNotEqual(manifest_digest(self.value), original)
        self.value["migrations"][0]["source_sha256"] = SOURCE
        self.value["migrations"][0]["operations"] = []
        self.assertNotEqual(manifest_digest(self.value), original)
