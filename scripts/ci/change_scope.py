"""Dependency-aware scope with verified integration-branch CI checkpoints."""

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

INTEGRATION_REFS = {"refs/heads/main", "refs/heads/backend-dev", "refs/heads/frontend-dev"}
SCOPE_BASELINE_VERSION = 2

FULL_BRANCHES = {
    "refs/heads/release/backend-intake-stability",
    "refs/heads/coder/production-tested-image-candidate",
    "refs/heads/main",
    "refs/heads/backend-dev",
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
    policy = Path(__file__).with_name("ci_policy.json")
    if policy.is_file():
        packages = json.loads(policy.read_text())["packages"]
        prefixes = tuple(prefix for key, (prefix, _) in packages.items() if key != "go_data_plane")
        # Independent packages have their own consumer suites. In a mixed
        # change they must not force the otherwise unrelated core suites.
        code = [(status, path) for status, path in code if not path.startswith(prefixes)]
    if not code:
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
    """Exclude only integration history covered by a verified CI checkpoint."""
    main_ref = "refs/heads/main"
    main = merge_bases("refs/remotes/origin/main")
    if len(main) != 1:
        raise ValueError("Ambiguous production merge base")
    try:
        main_checkpoint = verified_ci_base(main_ref, main[0])
    except ValueError:
        main_checkpoint = None
    if (
        not ref.startswith("refs/heads/")
        or ref in FULL_BRANCHES | INTEGRATION_REFS
        or ref.startswith(("refs/heads/release/", "refs/heads/ops/", "refs/heads/qa/"))
    ):
        if main_checkpoint is None:
            raise ValueError("No verified production checkpoint")
        return main_checkpoint

    candidates = [main_checkpoint] if main_checkpoint else []
    for name in ("backend-dev", "frontend-dev"):
        remote = "refs/remotes/origin/" + name
        if subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", remote], check=False
        ).returncode:
            continue
        bases = merge_bases(remote)
        if len(bases) != 1:
            continue
        try:
            candidates.append(verified_ci_base("refs/heads/" + name, bases[0]))
        except ValueError:
            # Inherited changes since the last successful checkpoint remain in
            # the diff; an unverified development ancestor is never a baseline.
            continue
    if not candidates:
        raise ValueError("No verified integration checkpoint")
    independent = subprocess.check_output(
        ["git", "merge-base", "--independent", *dict.fromkeys(candidates)], text=True
    ).split()
    if len(independent) == 1:
        return independent[0]
    if main_checkpoint:
        return main_checkpoint
    raise ValueError("Incomparable verified integration checkpoints")


def canonical_push_runs(ref):
    """Read only this repository's canonical CI workflow, not arbitrary checks."""
    if os.environ.get("GITHUB_REPOSITORY") != "quarj0/webhook-reliability-api":
        raise ValueError("Unexpected CI repository")
    token = os.environ.get("CI_SCOPE_TOKEN", "")
    if not token:
        raise ValueError("Missing read-only CI checkpoint credential")
    query = urlencode({
        "branch": ref.removeprefix("refs/heads/"),
        "event": "push", "per_page": 50,
    })
    request = Request(
        "https://api.github.com/repos/quarj0/webhook-reliability-api/"
        "actions/workflows/ci.yml/runs?" + query,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=10) as response:
        data = json.load(response)
    runs = data.get("workflow_runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        raise ValueError("Missing CI checkpoint history")
    return runs


def ancestor_of(older, newer):
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", older, newer], check=False
    ).returncode == 0


def checkpoint_policy_matches(sha):
    # Bootstrap requires a green run under this policy; a legacy green run
    # may have omitted changes from a preceding failed or cancelled push.
    try:
        source = subprocess.check_output(
            ["git", "show", sha + ":scripts/ci/change_scope.py"], text=True,
            stderr=subprocess.DEVNULL,
        )
        workflow = subprocess.check_output(
            ["git", "show", sha + ":.github/workflows/ci.yml"], text=True,
            stderr=subprocess.DEVNULL,
        )
        registry = json.loads(subprocess.check_output(
            ["git", "show", sha + ":scripts/ci/ci_policy.json"], text=True,
            stderr=subprocess.DEVNULL,
        ))["packages"]
        required = json.loads(Path(__file__).with_name("ci_policy.json").read_text())["packages"]
        if not all(registry.get(key) == value for key, value in required.items()):
            return False
    except (
        OSError, KeyError, TypeError, ValueError, AttributeError, subprocess.CalledProcessError,
    ):
        return False
    return (
        f"SCOPE_BASELINE_VERSION = {SCOPE_BASELINE_VERSION}\n" in source
        and "CI_SCOPE_TOKEN:" in workflow
        and "run: python3 scripts/ci/change_scope.py" in workflow
    )


def verified_ci_base(ref, before):
    """Find a successful same-branch ancestor at or before the push base."""
    if before == "0" * 40 or not ancestor_of(before, "HEAD"):
        raise ValueError("Push is not a verified fast-forward")
    branch = ref.removeprefix("refs/heads/")
    candidates = []
    for run in canonical_push_runs(ref):
        if not isinstance(run, dict):
            continue
        sha = run.get("head_sha")
        if (
            run.get("head_branch") == branch
            and run.get("event") == "push"
            and type(run.get("run_number")) is int
            and type(run.get("run_attempt")) is int
            and isinstance(sha, str)
            and re.fullmatch(r"[a-f0-9]{40}", sha)
            and sha != "0" * 40
        ):
            candidates.append(run)
    seen = set()
    for run in sorted(
        candidates, key=lambda row: (row["run_number"], row["run_attempt"]), reverse=True
    ):
        sha = run["head_sha"]
        if sha in seen:
            continue
        seen.add(sha)
        if (
            run.get("status") == "completed" and run.get("conclusion") == "success"
            and ancestor_of(sha, before) and checkpoint_policy_matches(sha)
        ):
            return sha
    # No trusted checkpoint: both callers fall back to full validation.
    raise ValueError("No verified successful CI checkpoint")


def changed_files():
    ref = os.environ.get("GITHUB_REF", "")
    if os.environ.get("GITHUB_EVENT_NAME") != "push":
        return []
    event = json.loads(Path(os.environ.get("GITHUB_EVENT_PATH", "")).read_text())
    before = event.get("before", "")
    if not isinstance(before, str) or not re.fullmatch(r"[a-f0-9]{40}", before):
        raise ValueError("Missing push base")
    base = verified_ci_base(ref, before) if ref in INTEGRATION_REFS else feature_diff_base(ref)
    changes = diff_paths(base)
    # Retain the actual push delta as well as all unvalidated accumulated
    # changes, so a revert or a failed earlier push cannot hide work.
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
