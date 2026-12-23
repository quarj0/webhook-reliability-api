"""Validate bridge publication evidence, not host admission or deployment.

The expected workflow ID, reviewed revision and run identity must come from
independent operator review. The caller must fetch run/job/log from GitHub,
not from the receipt. This deliberately does not accept an R2 admission
receipt or authorize schema changes, routing or Go ownership.
"""

import hashlib
import re
from datetime import UTC, datetime, timedelta

from production_candidate_admission import REPOSITORY, _matches, _verified_r2_payload
from production_legacy_bridge_roundtrip import (
    BASE_CONFIG,
    BASE_DIFF_IDS,
    DIGEST,
    RECIPE_REVISION,
    RECIPE_SHA256,
)
from production_legacy_receipt_audit import (
    ATTEMPT,
    IMAGE,
    JOB,
    RECEIPT_SHA256,
    REVISION,
    RUN,
)

WORKFLOW = ".github/workflows/release2-legacy-bridge-publication.yml"
PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
MARKER = b"Hookstride legacy bridge publication SHA256: "
STEPS = {
    "Pull only the exact verified legacy base",
    "Build locally and verify the exact overlay without publishing",
    "Verify existing private bridge package and reviewed revision",
    "Publish isolated bridge and verify registry round trip",
    "Recheck package privacy after publication",
    "Preserve publication evidence (not an admission receipt)",
}
OVERLAY = {
    "apps/billing/refunds.py": "8bbbc438386a6b76b4a14aa8b22a732989224300ce61322d685105cb76aafff7",
    "apps/controlplane/templates/dashboard/billing.html": (
        "f48bdd66341e725dd7fddb6290b9be30749ac9e465d83031f507321e66be3c77"
    ),
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_publication(
    *, reviewed_revision, workflow_id, run_id, attempt, run, jobs, data, log,
):
    require(
        isinstance(reviewed_revision, str) and re.fullmatch(r"[0-9a-f]{40}", reviewed_revision)
        and all(type(x) is int and x > 0 for x in (workflow_id, run_id, attempt)),
        "Invalid independently reviewed publication identity.",
    )
    require(
        _matches(
            run, id=run_id, run_attempt=attempt, workflow_id=workflow_id,
            path=WORKFLOW, event="workflow_dispatch", head_branch="main",
            head_sha=reviewed_revision, status="completed", conclusion="success",
        )
        and all(_matches(run.get(key), full_name=REPOSITORY)
                for key in ("repository", "head_repository")),
        "Publication was not a successful reviewed main dispatch.",
    )
    require(isinstance(jobs, list), "Missing publication jobs.")
    matches = [job for job in jobs if _matches(job, name="publish")]
    require(len(matches) == 1, "Expected exactly one publication job.")
    job = matches[0]
    job_id = job.get("id")
    require(
        type(job_id) is int and job_id > 0
        and _matches(job, run_id=run_id, run_attempt=attempt, head_sha=reviewed_revision,
                     status="completed", conclusion="success")
        and job.get("check_run_url") == (
            f"https://api.github.com/repos/{REPOSITORY}/check-runs/{job_id}"
        ),
        "Publication job does not match the exact attempt.",
    )
    steps = job.get("steps")
    require(isinstance(steps, list), "Missing publication steps.")
    for name in STEPS:
        selected = [step for step in steps if _matches(step, name=name)]
        require(
            len(selected) == 1 and _matches(selected[0], status="completed", conclusion="success"),
            "Required publication evidence step did not pass.",
        )
    ended = job.get("completed_at")
    require(
        isinstance(ended, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", ended,
        ),
        "Invalid publication completion timestamp.",
    )
    require(
        timedelta(0) <= datetime.now(UTC) - datetime.fromisoformat(ended) <= timedelta(days=14),
        "Publication evidence expired or future-dated.",
    )
    receipt = _verified_r2_payload(data, log, MARKER)
    expected = {
        "kind": "legacy-bridge-registry-roundtrip-only",
        "deployment_authorized": False,
        "base": IMAGE,
        "recipe_revision": RECIPE_REVISION,
        "recipe_sha256": RECIPE_SHA256,
        "layer_count": 9,
        "repository": REPOSITORY,
        "publication_workflow": WORKFLOW,
        "historical_run": RUN,
        "historical_attempt": ATTEMPT,
        "historical_job": JOB,
        "historical_revision": REVISION,
        "historical_config_id": BASE_CONFIG,
        "historical_diff_ids_sha256": BASE_DIFF_IDS,
        "overlay_sha256": OVERLAY,
        "publication_run": run_id,
        "publication_attempt": attempt,
        "publication_revision": reviewed_revision,
        "historical_receipt_sha256_expected": RECEIPT_SHA256,
        "published": True,
    }
    require(
        _matches(receipt, **expected)
        and set(receipt) == set(expected) | {
            "bridge_image", "bridge_manifest_digest", "bridge_config_id",
        },
        "Publication evidence fields do not match reviewed inputs.",
    )
    manifest, config = receipt["bridge_manifest_digest"], receipt["bridge_config_id"]
    require(
        all(isinstance(x, str) and DIGEST.fullmatch(x) for x in (manifest, config))
        and manifest != IMAGE.rsplit("@", 1)[1] and config != BASE_CONFIG
        and receipt["bridge_image"] == f"{PACKAGE}@{manifest}",
        "Unexpected bridge package, manifest or config identity.",
    )
    return {
        "kind": "verified-publication-evidence-only",
        "deployment_authorized": False,
        "image": receipt["bridge_image"],
        "publication_job": job_id,
        "publication_revision": reviewed_revision,
        "publication_workflow_id": workflow_id,
        "publication_run": run_id,
        "publication_attempt": attempt,
        "publication_sha256": hashlib.sha256(data).hexdigest(),
        "bridge_config_id": config,
    }
