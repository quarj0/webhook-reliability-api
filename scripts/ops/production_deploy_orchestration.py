"""Conservative API-only rollout policy for Hookstride's managed production route.

This coordinator accepts a trusted host adapter, not an arbitrary job payload.
It does not execute Docker, enable a timer or migrate a database itself.
"""
import re
from pathlib import PurePosixPath
from typing import NamedTuple

from discover_production_candidate import SHA, main_revision
from production_candidate_admission import IMAGE

# These are Django URL/display modules, not worker or shared delivery code.
# Any other runtime diff requires a full-stack release plan.
WEB_MODULES = frozenset({
    "config/api_urls.py",
    "config/docs.py",
    "config/public_pages.py",
    "config/urls.py",
})
# Host-only files in this controller revision are not loaded by the API or workers.
HOST_CONTROL = frozenset({
    "scripts/ops/discover_production_candidate.py",
    "scripts/ops/production_route_transaction.py",
    "scripts/ops/production_deploy_orchestration.py",
    "scripts/ops/test_production_candidate_discovery.py",
    "scripts/ops/test_production_route_transaction.py",
    "scripts/ops/test_production_deploy_orchestration.py",
    "scripts/ops/production_deploy_shadow.py",
    "scripts/ops/test_production_deploy_shadow.py",
    "scripts/ops/production_deploy_private.py",
    "scripts/ops/test_production_deploy_private.py",
    "scripts/ops/production_deploy_host.py",
    "scripts/ops/test_production_deploy_host.py",
    "scripts/ops/verify_production_candidate.py",
    "deploy/production/hookstride-api-rollout.service",
    "deploy/production/hookstride-api-rollout.timer",
    "docs/PRODUCTION_API_CUTOVER.md",
    # Offline initial provisioning renderer; ordinary rollouts never execute it.
    "deploy/go-production/render-fleet-bootstrap.sh",
})
# Exact non-runtime paths; do not exempt arbitrary workflows or root files.
NON_RUNTIME = frozenset({
    "README.md",
    ".github/workflows/codeql.yml",
    # Opt-in diagnostic client, never imported or executed by the runtime controller.
    "ops/reliability/synthetic.py",
})
SLOT = re.compile(r"hookstride-prod-private-(?:candidate|fallback|api)-([0-9a-f]{7})")


class RolloutResult(NamedTuple):
    status: str
    served_revision: str


def _revision(value):
    if not isinstance(value, str) or SHA.fullmatch(value) is None:
        raise ValueError("Expected an exact release SHA")
    return value


def _safe_path(path):
    if not isinstance(path, str) or not path or len(path) > 512:
        raise ValueError("Malformed change path")
    parsed = PurePosixPath(path)
    if (
        parsed.is_absolute() or ".." in parsed.parts or parsed.as_posix() != path
        or any(ord(ch) < 32 for ch in path) or "\\" in path
    ):
        raise ValueError("Malformed change path")
    return path


def _revision_tree(client, revision):
    """Read the complete immutable tree, not the capped comparison file list."""
    commit = client.metadata(f"/git/commits/{revision}")
    if commit.get("sha") != revision or not isinstance(commit.get("tree"), dict):
        raise ValueError("Commit tree identity could not be established")
    root = _revision(commit["tree"].get("sha"))
    result = client.metadata(f"/git/trees/{root}?recursive=1")
    entries = result.get("tree")
    if (
        result.get("sha") != root or result.get("truncated") is not False
        or not isinstance(entries, list)
    ):
        raise ValueError("Incomplete immutable release tree")
    tree = {}
    seen = set()
    modes = {"blob": {"100644", "100755", "120000"}, "commit": {"160000"}, "tree": {"040000"}}
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("Malformed tree entry")
        path = _safe_path(item.get("path"))
        kind, mode = item.get("type"), item.get("mode")
        if path in seen or not isinstance(kind, str) or mode not in modes.get(kind, set()):
            raise ValueError("Unexpected or duplicate tree entry")
        seen.add(path)
        sha = _revision(item.get("sha"))
        if kind != "tree":
            tree[path] = (kind, mode, sha)
    return tree


def changed_paths(client, before, proposed):
    _revision(before)
    _revision(proposed)
    comparison = client.metadata(f"/compare/{before}...{proposed}?per_page=1")
    base = comparison.get("base_commit")
    ancestor = comparison.get("merge_base_commit")
    if (
        comparison.get("status") != "ahead" or comparison.get("behind_by") != 0
        or not isinstance(base, dict) or base.get("sha") != before
        or not isinstance(ancestor, dict) or ancestor.get("sha") != before
    ):
        raise ValueError("Release is not a verified descendant of the live revision")
    files = comparison.get("files")
    if not isinstance(files, list):
        raise ValueError("Incomplete runtime comparison")
    # GitHub caps compare results at 300 files. Fall back to complete, exact
    # commit trees (including file mode, deleted files and both rename paths).
    if len(files) >= 300 or not files:
        previous = _revision_tree(client, before)
        candidate = _revision_tree(client, proposed)
        return {
            path for path in previous.keys() | candidate.keys()
            if previous.get(path) != candidate.get(path)
        }
    paths = set()
    for file in files:
        if not isinstance(file, dict) or file.get("status") not in {
            "added", "removed", "modified", "renamed"
        }:
            raise ValueError("Unexpected change status")
        keys = ("filename", "previous_filename") if file["status"] == "renamed" else ("filename",)
        for key in keys:
            paths.add(_safe_path(file.get(key)))
    return paths


def classify(paths):
    # Public frontend assets deploy independently. Do not recycle the API for
    # that tree alone; unknown paths do not silently become API-safe.
    relevant = {path for path in paths if not path.startswith("frontend/")}
    relevant -= HOST_CONTROL | NON_RUNTIME
    if not relevant:
        frontend_only = bool(paths) and all(path.startswith("frontend/") for path in paths)
        return "frontend-only" if frontend_only else "no-api-change"
    return "api-only" if relevant <= WEB_MODULES else "full-stack-review"


def run_once(host, github, discover_candidate, *, apply=False):
    """Validate the running state and optionally switch an API-only candidate.

    The adapter must implement a root-owned lock shared with manual cutovers,
    revision-aware origin/public readiness, private image preparation,
    schema/rollback checks, and a journaled switch with restart recovery.
    """
    with host.lock():
        # A stale or ambiguous transaction must block any new release.
        recovery = host.reconcile(apply=apply)
        active = host.active()
        revision = _revision(active["revision"])
        name = active.get("slot")
        match = SLOT.fullmatch(name) if isinstance(name, str) else None
        if not match or match[1] != revision[:7] or host.public_healthy(name) is not True:
            raise RuntimeError("Could not establish current production identity")
        if recovery == "rolled-back":
            return RolloutResult("rolled-back", revision)
        candidate = discover_candidate(github, revision)
        if not isinstance(candidate, dict) or candidate.get("status") not in {
            "current", "waiting", "ci-not-passed", "verified"
        }:
            raise ValueError("Invalid admission result")
        next_revision = _revision(candidate["revision"])
        if candidate["status"] != "verified":
            if (next_revision == revision) != (candidate["status"] == "current"):
                raise ValueError("Inconsistent current release")
            return RolloutResult(candidate["status"], revision)
        if (
            next_revision == revision or next_revision[:7] == revision[:7]
            or not isinstance(candidate.get("image"), str)
            or re.fullmatch(IMAGE, candidate["image"]) is None
        ):
            raise ValueError("Unexpected immutable candidate")
        policy = classify(changed_paths(github, revision, next_revision))
        if policy != "api-only":
            return RolloutResult(policy, revision)
        # Shadow mode is read-only; no image pull or candidate startup.
        if not apply:
            return RolloutResult("eligible-for-private-staging", revision)
        slot = f"hookstride-prod-private-candidate-{next_revision[:7]}"
        # Detect new pushes or a fresh rerun before starting or switching.
        if discover_candidate(github, revision) != candidate:
            return RolloutResult("release-changed", revision)
        host.stage_private(active, candidate, slot)
        if host.compatible(active, candidate, slot) is not True:
            return RolloutResult("candidate-not-compatible", revision)
        if (
            main_revision(github) != next_revision
            or discover_candidate(github, revision) != candidate
        ):
            return RolloutResult("release-changed", revision)
        host.switch(active, candidate, slot)
        return RolloutResult("switched", next_revision)
