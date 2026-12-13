"""Conservative feature-branch scope; main/manual runs always validate fully."""

import json
import os
import re
import subprocess
from pathlib import Path

FULL_BRANCHES = {
    "refs/heads/main",
    "refs/heads/backend-dev",
    "refs/heads/frontend-dev",
    "refs/heads/release/production-dependency-gate",
    "refs/heads/feature/ops-console-resilience",
    "refs/heads/fix/production-redis-dns",
    "refs/heads/fix/rootless-ci-socket-path",
    "refs/heads/fix/production-worker-isolation",
    "refs/heads/ops/neon-primary-migration",
    "refs/heads/ops/neon-idle-mode",
    "refs/heads/ops/ci-optimization",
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
            r"(?:^|/)" + re.escape(path.removeprefix("frontend/")) + "$" for _, path in changes
        ]
        return False, True, patterns
    return False, False, []


def validation_scope(changes, ref, event):
    """Return backend, frontend, integration, partial-browser, and patterns.

    Unknown paths, empty diffs and release branches fail open to full testing.
    Only ordinary Markdown documentation and backend test-only edits narrow
    scope without a corresponding runtime integration test.
    """
    full = (True, True, True, False, [])
    if (
        event != "push"
        or not ref.startswith("refs/heads/")
        or ref in FULL_BRANCHES
        or ref.startswith(("refs/heads/release/", "refs/heads/ops/", "refs/heads/qa/"))
        or not changes
        or any(status not in {"A", "M", "D"} for status, _ in changes)
    ):
        return full
    code = [
        (status, path)
        for status, path in changes
        if not (
            status in {"A", "M"}
            and (path == "README.md" or re.fullmatch(r"docs/[A-Za-z0-9_./-]+\.md", path))
        )
    ]
    if not code:
        return False, False, False, False, []
    policy = Path(__file__).with_name("ci_policy.json")
    if policy.is_file():
        packages = json.loads(policy.read_text())["packages"]
        prefixes = tuple(prefix for key, (prefix, _) in packages.items() if key != "go_data_plane")
        if prefixes and all(path.startswith(prefixes) for _, path in code):
            return False, False, False, False, []
    if any(path == "apps/webhooks/docs_catalog.json" for _, path in code):
        return full
    if all(path.startswith("frontend/") for _, path in code):
        _, partial, patterns = classify(code, ref, event)
        return False, True, not partial, partial, patterns
    if all(
        path.startswith(("apps/", "config/", "tests/"))
        or path in {"manage.py", "pyproject.toml", "uv.lock", ".python-version"}
        for _, path in code
    ):
        integration = any(
            not path.startswith("tests/") or path == "tests/e2e_devserver.py" for _, path in code
        )
        return True, False, integration, False, []
    return full


def diff_paths(base):
    raw = subprocess.check_output(
        ["git", "diff", "--name-status", "--no-renames", "-z", base, "HEAD"]
    )
    if not raw:
        return []
    fields = raw.decode("utf-8").split("\0")
    if fields[-1] != "" or len(fields[:-1]) % 2:
        raise ValueError("Unexpected git diff format")
    return list(zip(fields[0:-1:2], fields[1:-1:2], strict=True))


def merge_bases(remote):
    return subprocess.check_output(
        ["git", "merge-base", "--all", "HEAD", remote], text=True
    ).split()


def feature_diff_base(ref):
    """Use the closest unambiguous integration ancestor for feature pushes.

    Keep the production baseline for long-lived branches and release candidates.
    Never use a moving branch tip directly: unmerged target changes are not
    feature changes. Incomparable or ambiguous ancestors fall back to main.
    """
    main = merge_bases("refs/remotes/origin/main")
    if len(main) != 1:
        raise ValueError("Ambiguous production merge base")
    if (
        not ref.startswith("refs/heads/")
        or ref in FULL_BRANCHES
        or ref.startswith(("refs/heads/release/", "refs/heads/ops/", "refs/heads/qa/"))
    ):
        return main[0]
    candidates = main[:]
    for name in ("backend-dev", "frontend-dev"):
        remote = "refs/remotes/origin/" + name
        if subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", remote], check=False
        ).returncode:
            return main[0]
        bases = merge_bases(remote)
        if len(bases) != 1:
            return main[0]
        candidates.extend(bases)
    independent = subprocess.check_output(
        ["git", "merge-base", "--independent", *dict.fromkeys(candidates)], text=True
    ).split()
    return independent[0] if len(independent) == 1 else main[0]


def changed_files():
    base = feature_diff_base(os.environ.get("GITHUB_REF", ""))
    changes = diff_paths(base)
    # A revert can disappear from the cumulative diff against main. Include
    # the actual push delta too, and fall back to full CI if it is unavailable.
    if os.environ.get("GITHUB_EVENT_NAME") == "push":
        event = json.loads(Path(os.environ.get("GITHUB_EVENT_PATH", "")).read_text())
        before = event.get("before", "")
        if not isinstance(before, str) or not re.fullmatch(r"[a-f0-9]{40}", before):
            raise ValueError("Missing push base")
        if before != "0" * 40:
            changes.extend(diff_paths(before))
    return list(dict.fromkeys(changes))


def main():
    try:
        changes = changed_files()
        backend, frontend, integration, e2e_only, patterns = validation_scope(
            changes,
            os.environ.get("GITHUB_REF", ""),
            os.environ.get("GITHUB_EVENT_NAME", ""),
        )
        # Verify each selected spec actually exists at this checkout.
        if e2e_only and not all(Path(p).is_file() for _, p in changes if p.startswith("frontend/")):
            backend, frontend, integration, e2e_only, patterns = True, True, True, False, []
    except (OSError, ValueError, subprocess.CalledProcessError):
        backend, frontend, integration, e2e_only, patterns = True, True, True, False, []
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
