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
    "refs/heads/backend-dev",
    "refs/heads/frontend-dev",
    "refs/heads/feature/ops-console-resilience",
    "refs/heads/fix/production-redis-dns",
    "refs/heads/fix/rootless-ci-socket-path",
}


def full_validation(ref, event, changes):
    return (
        event != "push"
        or not ref.startswith("refs/heads/")
        or ref in FULL_BRANCHES
        or ref.startswith(("refs/heads/release/", "refs/heads/qa/"))
        or not changes
    )


def classify(changes, ref, event):
    full = (True, False, [])
    if full_validation(ref, event, changes):
        return full
    changes = [(status, path) for status, path in changes if not documentation(path)]
    if not changes:
        return False, False, []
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


def documentation(path):
    return path.endswith(".md") and (path.startswith("docs/") or path == "README.md")


def required_jobs(changes, ref, event):
    """Select reusable jobs conservatively; unknown paths require all checks."""
    if full_validation(ref, event, changes):
        return True, True, True
    paths = [path for _, path in changes if not documentation(path)]
    if not paths:
        return False, False, False
    backend, partial, _ = classify(changes, ref, event)
    if not backend:
        return False, True, not partial
    # Backend implementation can alter frontend contracts. Keep cross-stack
    # acceptance, and run full frontend checks for shared/unknown changes.
    if all(
        path.startswith(("apps/", "config/", "tests/"))
        or path in {"manage.py", "pyproject.toml", "uv.lock", ".python-version"}
        for path in paths
    ) and "apps/webhooks/docs_catalog.json" not in paths:
        return True, False, True
    return True, True, True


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
        ref = os.environ.get("GITHUB_REF", "")
        event = os.environ.get("GITHUB_EVENT_NAME", "")
        backend, frontend, integration = required_jobs(changes, ref, event)
        _, e2e_only, patterns = classify(changes, ref, event)
        # Verify each selected spec actually exists at this checkout.
        if e2e_only and not all(Path(p).is_file() for _, p in changes if not documentation(p)):
            backend, frontend, integration = True, True, True
            e2e_only, patterns = False, []
    except (OSError, ValueError, subprocess.CalledProcessError):
        backend, frontend, integration = True, True, True
        e2e_only, patterns = False, []
    output = (
        f"backend_required={str(backend).lower()}\n"
        f"frontend_required={str(frontend).lower()}\n"
        f"integration_required={str(integration).lower()}\n"
        f"e2e_only={str(e2e_only).lower()}\n"
        f"e2e_patterns={json.dumps(patterns)}\n"
    )
    print(output, end="")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            handle.write(output)


if __name__ == "__main__":
    main()
