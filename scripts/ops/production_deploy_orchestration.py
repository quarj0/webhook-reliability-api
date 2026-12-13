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
})
SLOT = re.compile(r"hookstride-prod-private-(?:candidate|fallback|api)-([0-9a-f]{7})")


class RolloutResult(NamedTuple):
    status: str
    served_revision: str


def _revision(value):
    if not isinstance(value, str) or SHA.fullmatch(value) is None:
        raise ValueError("Expected an exact release SHA")
    return value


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
    # GitHub caps a comparison at 300 files; at the bound completeness is unknown.
    if not isinstance(files, list) or not 0 < len(files) < 300:
        raise ValueError("Incomplete or empty runtime comparison")
    paths = set()
    for file in files:
        if not isinstance(file, dict) or file.get("status") not in {
            "added", "removed", "modified", "renamed"
        }:
            raise ValueError("Unexpected change status")
        keys = ("filename", "previous_filename") if file["status"] == "renamed" else ("filename",)
        for key in keys:
            path = file.get(key)
            if not isinstance(path, str) or not path or len(path) > 512:
                raise ValueError("Malformed change path")
            parsed = PurePosixPath(path)
            if (
                parsed.is_absolute() or ".." in parsed.parts or parsed.as_posix() != path
                or any(ord(ch) < 32 for ch in path) or "\\" in path
            ):
                raise ValueError("Malformed change path")
            paths.add(path)
    return paths


def classify(paths):
    # Public frontend assets deploy independently. Do not recycle the API for
    # that tree alone; unknown paths do not silently become API-safe.
    relevant = {path for path in paths if not path.startswith("frontend/")} - HOST_CONTROL
    if not relevant:
        frontend_only = all(path.startswith("frontend/") for path in paths)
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
