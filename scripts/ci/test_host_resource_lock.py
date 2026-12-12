"""Exercise host-local CI coordination without Docker or deployment access."""

import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HELPER = Path(__file__).with_name("host-resource-lock.sh")


class HostResourceLockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lock = str(Path(self.temp.name) / "resource.lock")

    def command(self, mode, *command, timeout="0.1"):
        return ["bash", str(HELPER), mode, self.lock, timeout, *command]

    def start_holder(self, mode):
        child = subprocess.Popen(
            self.command(
                mode, sys.executable, "-u", "-c", "print('held'); input()", timeout="2"
            ),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.addCleanup(self.stop_holder, child)
        # Read the wrapper's diagnostic followed by the child readiness marker.
        for _ in range(2):
            self.assertTrue(select.select([child.stdout], [], [], 5)[0])
            if child.stdout.readline().strip() == "held":
                return child
        self.fail("Lock holder never acquired the lock")

    @staticmethod
    def stop_holder(child):
        if child.poll() is None:
            child.communicate("\n", timeout=5)
        else:
            child.communicate(timeout=5)

    def run_mode(self, mode, exit_code=0):
        return subprocess.run(
            self.command(mode, sys.executable, "-c", f"raise SystemExit({exit_code})"),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).returncode

    def test_capacity_excludes_cooperating_fixtures(self):
        holder = self.start_holder("go-ci-open-loop")
        self.assertEqual(self.run_mode("organization-ci"), 75)
        self.assertEqual(self.run_mode("go-load"), 75)
        self.stop_holder(holder)
        self.assertEqual(self.run_mode("organization-ci"), 0)

    def test_shared_fixtures_can_overlap_but_block_capacity(self):
        holder = self.start_holder("go-ci-reliability")
        self.assertEqual(self.run_mode("sdk-native-check"), 0)
        self.assertEqual(self.run_mode("go-ci-open-loop"), 75)
        self.stop_holder(holder)
        self.assertEqual(self.run_mode("go-ci-open-loop"), 0)

    def test_command_failure_does_not_pass_or_leak_lock(self):
        self.assertEqual(self.run_mode("go-ci-open-loop", 42), 42)
        self.assertEqual(self.run_mode("go-ci-open-loop"), 0)
        self.assertEqual(self.run_mode("unknown-mode"), 2)


if __name__ == "__main__":
    unittest.main()
