"""Read-only validation of a production candidate against trusted GitHub evidence."""

import hashlib
import io
import json
import re
import zipfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

REPOSITORY = "quarj0/webhook-reliability-api"
WORKFLOW_ID = 357343633
RECEIPT_NAME = "hookstride-production-candidate.json"
IMAGE = r"ghcr\.io/quarj0/hookstride-production-django@sha256:[0-9a-f]{64}"
BUILD_STEP = "Build and rehearse production isolation on disposable rootless engine"
ARTIFACT_STEP = "Upload exact tested production candidate digest"
R2_STEP = "Publish exact tested production candidate receipt to R2"
REQUIRED_STEPS = {BUILD_STEP, ARTIFACT_STEP}
RECEIPT_HASH_MARKER = b"Hookstride production R2 receipt SHA256: "
GO_BUILD_STEP = "Build and rehearse exact production Go images"
GO_R2_STEP = "Publish exact tested production Go image receipt to R2"
GO_HASH_MARKER = b"Hookstride production Go R2 receipt SHA256: "
GO_IMAGES = {
    "go": r"ghcr\.io/quarj0/hookstride-production-go@sha256:[0-9a-f]{64}",
    "go_egress": r"ghcr\.io/quarj0/hookstride-production-go-egress@sha256:[0-9a-f]{64}",
}
MAX_ARCHIVE_BYTES = 16384
MAX_RECEIPT_BYTES = 2048


def _matches(value, **expected):
    return isinstance(value, Mapping) and all(
        key in value and type(value[key]) is type(item) and value[key] == item
        for key, item in expected.items()
    )


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate receipt field.")
        result[key] = value
    return result


def _read_receipt(archive):
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as packaged:
            members = packaged.infolist()
            if (
                len(members) != 1
                or members[0].filename != RECEIPT_NAME
                or not 1 <= members[0].file_size <= MAX_RECEIPT_BYTES
            ):
                raise ValueError("Unexpected receipt archive contents.")
            with packaged.open(members[0]) as stream:
                data = stream.read(MAX_RECEIPT_BYTES + 1)
            if len(data) != members[0].file_size:
                raise ValueError("Invalid receipt length.")
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, UnicodeError) as exc:
        raise ValueError("Unreadable receipt archive.") from exc


def _validate_run(main_revision, run, jobs, required_steps):
    if not isinstance(main_revision, str) or not re.fullmatch(r"[0-9a-f]{40}", main_revision):
        raise ValueError("Invalid main revision.")
    if not _matches(
        run,
        workflow_id=WORKFLOW_ID,
        path=".github/workflows/ci.yml",
        event="push",
        head_branch="main",
        head_sha=main_revision,
        status="completed",
        conclusion="success",
    ) or not all(
        _matches(run.get(field), full_name=REPOSITORY)
        for field in ("repository", "head_repository")
    ):
        raise ValueError("Not a successful CI push for the current main revision.")
    run_id, attempt = run.get("id"), run.get("run_attempt")
    if any(type(value) is not int or value < 1 for value in (run_id, attempt)):
        raise ValueError("Invalid CI run identity.")
    docker = [job for job in jobs if _matches(job, name="docker")]
    if len(docker) != 1 or not _matches(
        docker[0],
        run_id=run_id,
        head_sha=main_revision,
        status="completed",
        conclusion="success",
    ):
        raise ValueError("Exact Docker rehearsal job did not pass.")
    steps = docker[0].get("steps", [])
    for name in required_steps:
        matches = [step for step in steps if _matches(step, name=name)]
        if len(matches) != 1 or not _matches(matches[0], status="completed", conclusion="success"):
            raise ValueError("Required candidate rehearsal or upload step did not pass.")
    return docker[0]


def _validate_receipt(receipt, main_revision, run):
    run_id, attempt = run["id"], run["run_attempt"]
    if not _matches(
        receipt,
        schema_version=1,
        repository=REPOSITORY,
        branch="main",
        revision=main_revision,
        run_id=run_id,
        run_attempt=attempt,
    ):
        raise ValueError("Receipt does not match the authorized main CI attempt.")
    image = receipt.get("image")
    if not isinstance(image, str) or not re.fullmatch(IMAGE, image):
        raise ValueError("Receipt did not contain an approved digest-pinned image.")
    return image


def admit_candidate(*, main_revision, run, jobs, artifact, archive):
    """Validate the legacy GitHub artifact transport."""
    _validate_run(main_revision, run, jobs, REQUIRED_STEPS)
    run_id, attempt = run["id"], run["run_attempt"]
    if not _matches(
        artifact,
        name=f"hookstride-production-candidate-{run_id}-{attempt}",
        expired=False,
    ) or not _matches(artifact.get("workflow_run"), id=run_id, head_sha=main_revision):
        raise ValueError("Artifact is not from the exact CI run and attempt.")
    if not isinstance(archive, bytes) or not 1 <= len(archive) <= MAX_ARCHIVE_BYTES:
        raise ValueError("Invalid receipt archive size.")
    if artifact.get("digest") != f"sha256:{hashlib.sha256(archive).hexdigest()}":
        raise ValueError("Receipt archive did not match GitHub's artifact digest.")
    receipt = _read_receipt(archive)
    return _validate_receipt(receipt, main_revision, run)


def select_receipt_transport(*, main_revision, run, jobs):
    job = _validate_run(main_revision, run, jobs, {BUILD_STEP})
    successes = [
        step["name"] for step in job.get("steps", [])
        if isinstance(step, Mapping)
        and step.get("name") in {R2_STEP, ARTIFACT_STEP}
        and _matches(step, status="completed", conclusion="success")
    ]
    if len(successes) != 1:
        raise ValueError("Expected exactly one successful receipt transport.")
    return "r2" if successes == [R2_STEP] else "artifact"


def r2_job_id(*, main_revision, run, jobs):
    job = _validate_run(main_revision, run, jobs, {BUILD_STEP, R2_STEP})
    return _exact_r2_job_id(job, run)


def _exact_r2_job_id(job, run):
    job_id = job.get("id")
    if (
        type(job_id) is not int or job_id < 1
        or not _matches(job, run_attempt=run["run_attempt"])
        or job.get("check_run_url") != (
            f"https://api.github.com/repos/{REPOSITORY}/check-runs/{job_id}"
        )
    ):
        raise ValueError("Docker job was not bound to the exact run attempt.")
    ended = job.get("completed_at")
    if not isinstance(ended, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", ended,
    ):
        raise ValueError("Invalid Docker completion timestamp.")
    age = datetime.now(UTC) - datetime.fromisoformat(ended)
    if not timedelta(0) <= age <= timedelta(days=14):
        raise ValueError("R2 receipt has expired or is future-dated.")
    return job_id


def admit_r2_candidate(*, main_revision, run, jobs, data, log):
    """Require bounded R2 bytes and a checksum from the trusted exact job."""
    r2_job_id(main_revision=main_revision, run=run, jobs=jobs)
    receipt = _verified_r2_payload(data, log, RECEIPT_HASH_MARKER)
    return _validate_receipt(receipt, main_revision, run)


def _verified_r2_payload(data, log, marker):
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_RECEIPT_BYTES:
        raise ValueError("Empty or oversized R2 receipt.")
    if not isinstance(log, bytes) or not 1 <= len(log) <= 16 * 1024 * 1024:
        raise ValueError("Empty or oversized Docker job log.")
    prefix = rb"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z )?"
    hashes = re.findall(
        rb"(?m)^" + prefix + marker + rb"([0-9a-f]{64})\r?$", log,
    )
    if hashes != [hashlib.sha256(data).hexdigest().encode("ascii")]:
        raise ValueError("R2 receipt does not match GitHub's Docker job checksum.")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)


def validate_go_receipt(receipt, main_revision, run):
    if not _matches(
        receipt,
        schema_version=1,
        kind="go-runtime-image-set",
        repository=REPOSITORY,
        branch="main",
        revision=main_revision,
        run_id=run["id"],
        run_attempt=run["run_attempt"],
    ):
        raise ValueError("Go receipt does not match the authorized main CI attempt.")
    if set(receipt) != {
        "schema_version", "kind", "repository", "branch", "revision",
        "run_id", "run_attempt", "images",
    }:
        raise ValueError("Unexpected Go receipt fields.")
    images = receipt.get("images")
    if not isinstance(images, dict) or set(images) != set(GO_IMAGES):
        raise ValueError("Incomplete or unexpected Go image set.")
    for role, pattern in GO_IMAGES.items():
        if not isinstance(images[role], str) or not re.fullmatch(pattern, images[role]):
            raise ValueError("Go receipt contains an unapproved image reference.")
    return dict(images)


def go_r2_job_id(*, main_revision, run, jobs):
    job = _validate_run(main_revision, run, jobs, {BUILD_STEP, GO_BUILD_STEP, GO_R2_STEP})
    return _exact_r2_job_id(job, run)


def admit_go_r2_candidate(*, main_revision, run, jobs, data, log):
    """Verify separate Go image evidence; never treat it as rollout approval."""
    go_r2_job_id(main_revision=main_revision, run=run, jobs=jobs)
    receipt = _verified_r2_payload(data, log, GO_HASH_MARKER)
    return validate_go_receipt(receipt, main_revision, run)
