"""Classify a trusted production Git tree diff without touching the runtime."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

SHA = re.compile(r"[a-f0-9]{40}")


def _git(root, *args):
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", str(root), *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20,
    ).stdout


def deployment_required(root, deployed, candidate):
    """Use an operator-verified deployed SHA and a separately verified candidate SHA.

    A frontend-only diff is safe to skip because this directory is excluded
    from the backend Docker context and released independently. Everything
    else requires the full release gates; this never selects an API-only
    cutover.
    """
    if any(not isinstance(sha, str) or not SHA.fullmatch(sha) for sha in (deployed, candidate)):
        raise ValueError("Both revisions must be exact commit SHAs.")
    for sha in (deployed, candidate):
        kind = _git(root, "cat-file", "-t", sha).strip()
        if kind != b"commit":
            raise ValueError("Both exact revisions must be local commits.")
    _git(root, "merge-base", "--is-ancestor", deployed, candidate)
    diff = _git(
        root, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
        deployed, candidate, "--",
    )
    if diff and not diff.endswith(b"\0"):
        raise ValueError("Malformed Git tree diff.")
    if not diff:
        return False
    if any(not path.startswith(b"frontend/") for path in diff.split(b"\0")[:-1]):
        return True
    rules = _git(root, "show", f"{candidate}:.dockerignore").splitlines()
    if b"frontend/" not in rules or any(line.lstrip().startswith(b"!") for line in rules):
        return True
    tree = _git(root, "ls-tree", "-r", "-z", "--name-only", candidate)
    return any(
        path.endswith(b".dockerignore")
        and path != b".dockerignore" and not path.startswith(b"frontend/")
        for path in tree.split(b"\0")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("deployed")
    parser.add_argument("candidate")
    args = parser.parse_args()
    try:
        required = deployment_required(args.repository, args.deployed, args.candidate)
    except (ValueError, OSError, subprocess.SubprocessError):
        print("Cannot classify production change; do not deploy automatically.", file=sys.stderr)
        return 1
    print("release-required" if required else "no-runtime-change")
    return 0


if __name__ == "__main__":
    sys.exit(main())
