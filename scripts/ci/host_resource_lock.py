"""Supervise a cooperating CI command and retain its lock through cleanup."""

import fcntl
import os
import signal
import subprocess
import sys
import time
from contextlib import suppress

EXCLUSIVE = {"go-ci-open-loop", "go-load", "go-diagnostics", "go-delivery-load"}
SHARED = {
    "backend-dev",
    "go-reliability-test",
    "go-ci-reliability",
    "sdk-native-check",
    "organization-ci",
}


def main():
    mode, lock_path, timeout, *command = sys.argv[1:]
    if mode not in EXCLUSIVE | SHARED or not command:
        print("Invalid CI resource lock mode or missing command.", file=sys.stderr)
        return 2

    child = None
    interrupted = None
    forwarded = False

    def forward_pending():
        nonlocal forwarded
        if child is None or interrupted is None or forwarded:
            return
        forwarded = True
        with suppress(ProcessLookupError):
            os.killpg(child.pid, interrupted)

    def forward(signum, _frame):
        nonlocal interrupted
        if interrupted is None:
            interrupted = signum
            forward_pending()

    signal.signal(signal.SIGINT, forward)
    signal.signal(signal.SIGTERM, forward)
    os.umask(0o077)
    flags = fcntl.LOCK_EX if mode in EXCLUSIVE else fcntl.LOCK_SH
    deadline = time.monotonic() + float(timeout)
    print(f"Waiting for {mode} CI resource lock (up to {timeout}s).", file=sys.stderr)
    with open(lock_path, "a", encoding="utf-8") as lock:
        while interrupted is None:
            try:
                fcntl.flock(lock, flags | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return 75
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        if interrupted is not None:
            return 128 + interrupted

        # The supervisor owns the descriptor. A separate child process group
        # receives cancellation once; subsequent signals must not abort cleanup.
        child = subprocess.Popen(command, start_new_session=True, close_fds=True)
        # A signal may arrive while Popen is creating the child.
        forward_pending()
        status = child.wait()
        if interrupted is not None:
            return 128 + interrupted
        return status if status >= 0 else 128 - status


if __name__ == "__main__":
    sys.exit(main())
