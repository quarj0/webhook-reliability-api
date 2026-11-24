"""Conservative feature-branch scope; main/manual runs always validate fully."""

import json
import os
import re
import subprocess
from pathlib import Path

FULL_BRANCHES = {
    "refs/heads/main",
    "refs/heads/fix/production-worker-isolation",
    "refs/heads/ops/neon-primary-migration",
    "refs/heads/ops/neon-idle-mode",
    "refs/heads/ops/ci-optimization",
    "refs/heads/ops/ci-runner-efficiency",
}


def classify(changes, ref, event):
    full = (True, False, [])
    if event != "push" or not ref.startswith("refs/heads/") or ref in FULL_BRANCHES or not changes:
        return full
    if any(not path.startswith("frontend/") for _, path in changes):
        return full
    # Deletions, renames (represented as delete/add), and shared fixtures must
    # never select a partial browser suite. Only added/modified specs qualify.
    if all(
        status in {"A", "M"}
        and re.fullmatch(r"frontend/tests/e2e/[A-Za-z0-9_./-]+\.spec\.ts", path)
        for status, path in changes
    ):
        patterns = [
            r"(?:^|/)" + re.escape(path.removeprefix("frontend/")) + "$"
            for _, path in changes
        ]
        return False, True, patterns
    return False, False, []


def changed_files():
    base = subprocess.check_output(
        ["git", "merge-base", "HEAD", "refs/remotes/origin/main"], text=True
    ).strip()
    raw = subprocess.check_output(
        ["git", "diff", "--name-status", "--no-renames", "-z", base, "HEAD"]
    )
    if not raw:
        return []
    fields = raw.decode("utf-8").split("\0")
    if fields[-1] != "" or len(fields[:-1]) % 2:
        raise ValueError("Unexpected git diff format")
    return list(zip(fields[0:-1:2], fields[1:-1:2], strict=True))


def main():
    try:
        changes = changed_files()
        backend, e2e_only, patterns = classify(
            changes,
            os.environ.get("GITHUB_REF", ""),
            os.environ.get("GITHUB_EVENT_NAME", ""),
        )
        # Verify each selected spec actually exists at this checkout.
        if e2e_only and not all(Path(p).is_file() for _, p in changes):
            backend, e2e_only, patterns = True, False, []
    except (OSError, ValueError, subprocess.CalledProcessError):
        backend, e2e_only, patterns = True, False, []
    output = (
        f"backend_required={str(backend).lower()}\n"
        f"e2e_only={str(e2e_only).lower()}\n"
        f"e2e_patterns={json.dumps(patterns)}\n"
    )
    print(output, end="")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            handle.write(output)


if __name__ == "__main__":
    main()
