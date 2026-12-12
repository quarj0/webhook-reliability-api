"""Exercise host-local CI coordination without Docker or deployment access."""

import os
import select
import shlex
import signal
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
        self.assertTrue(select.select([child.stdout], [], [], 5)[0])
        self.assertEqual(child.stdout.readline().strip(), "held")
        return child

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

    def test_wrapper_reexec_preserves_sdk_arguments(self):
        rootless = HELPER.with_name("rootless-docker.sh").read_text()
        start = rootless.index("# Cooperative host-local scheduling:")
        end = rootless.index("# Host package managers", start)
        block = rootless[start:end].replace(
            'runtime_dir="/run/user/$(id -u)"',
            "runtime_dir=" + shlex.quote(self.temp.name),
        ).replace(
            'lock_helper="$(dirname "$0")/host-resource-lock.sh"',
            "lock_helper=" + shlex.quote(str(HELPER)),
        )
        fixture = Path(self.temp.name) / "wrapper.sh"
        fixture.write_text(
            'set -euo pipefail\nmode="$1"\n' + block + '\nprintf "%s\\n" "$@"\n'
        )
        for args in (["sdk-native-check", "java", "21"], ["sdk-native-check", "php"]):
            result = subprocess.run(
                ["bash", str(fixture), *args],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            self.assertEqual(result.stdout.splitlines(), args)

    def test_cancellation_retains_lock_until_cleanup_finishes(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signum=signum):
                release = Path(self.temp.name) / f"release-{signum}"
                script = (
                    'trap \'echo cleaning; while [ ! -f "$1" ]; do sleep 0.05; done\' EXIT; '
                    "trap 'exit 130' INT; trap 'exit 143' TERM; "
                    "echo held; while :; do sleep 0.05; done"
                )
                child = subprocess.Popen(
                    self.command("go-ci-open-loop", "bash", "-c", script, "_", str(release)),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=True,
                )
                try:
                    self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                    self.assertEqual(child.stdout.readline().strip(), "held")
                    os.killpg(child.pid, signum)
                    self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                    self.assertEqual(child.stdout.readline().strip(), "cleaning")
                    self.assertEqual(self.run_mode("go-ci-open-loop"), 75)
                    self.assertIsNone(child.poll())
                finally:
                    release.touch()
                    if child.poll() is None:
                        child.send_signal(signal.SIGTERM)
                    child.communicate(timeout=5)
                self.assertEqual(child.returncode, 128 + signum)
                self.assertEqual(self.run_mode("go-ci-open-loop"), 0)

    def test_command_failure_does_not_pass_or_leak_lock(self):
        self.assertEqual(self.run_mode("go-ci-open-loop", 42), 42)
        self.assertEqual(self.run_mode("go-ci-open-loop"), 0)
        self.assertEqual(self.run_mode("unknown-mode"), 2)


if __name__ == "__main__":
    unittest.main()
