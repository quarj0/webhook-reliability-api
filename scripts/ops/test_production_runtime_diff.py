import subprocess
import tempfile
import unittest
from pathlib import Path

from production_runtime_diff import deployment_required


class ProductionRuntimeDiffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.write(".dockerignore", "frontend/\n")
        self.write("apps/support/api.py", "old backend")
        self.write("frontend/src/page.tsx", "old frontend")
        self.deployed = self.commit("baseline")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True).strip()

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def test_same_revision_and_frontend_only_are_noops(self):
        self.assertFalse(deployment_required(self.root, self.deployed, self.deployed))
        self.write("frontend/src/page.tsx", "new page")
        self.assertFalse(deployment_required(self.root, self.deployed, self.commit("frontend")))

    def test_unreleased_backend_change_is_not_hidden_by_new_frontend_commit(self):
        self.write("apps/support/api.py", "new backend")
        self.commit("backend")
        self.write("frontend/src/page.tsx", "new page")
        self.assertTrue(deployment_required(self.root, self.deployed, self.commit("frontend")))

    def test_backend_renamed_into_frontend_is_still_a_runtime_change(self):
        self.git("mv", "apps/support/api.py", "frontend/src/moved.py")
        self.assertTrue(deployment_required(self.root, self.deployed, self.commit("rename")))

    def test_unknown_and_non_ancestor_revisions_refuse(self):
        self.write("apps/support/api.py", "change")
        newer = self.commit("newer")
        with self.assertRaises(subprocess.CalledProcessError):
            deployment_required(self.root, newer, self.deployed)
        with self.assertRaises(ValueError):
            deployment_required(self.root, "main", newer)

    def test_frontend_change_is_not_skipped_with_unreviewed_ignore_rules(self):
        self.write("Dockerfile.dockerignore", ".git")
        deployed = self.commit("new Docker ignore policy")
        self.write("frontend/src/page.tsx", "new page")
        self.assertTrue(deployment_required(self.root, deployed, self.commit("frontend")))
