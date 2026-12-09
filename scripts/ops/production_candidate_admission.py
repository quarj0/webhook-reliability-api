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
REHEARSAL_STEP = "Build and rehearse production isolation on disposable rootless engine"
ANNOTATION_STEP = "Record exact tested production candidate digest"
ANNOTATION_TITLE = "Hookstride production candidate v1"
ANNOTATION_PATH = ".github/workflows/ci.yml"
GITHUB_ACTIONS_APP_ID = 15368
REQUIRED_STEPS = {REHEARSAL_STEP, "Upload exact tested production candidate digest"}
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
    """Validate the legacy artifact transport for runs that used it."""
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


def candidate_check_id(*, main_revision, run, jobs):
    job = _validate_run(main_revision, run, jobs, {REHEARSAL_STEP, ANNOTATION_STEP})
    check_id = job.get("id")
    if (
        type(check_id) is not int or check_id < 1
        or not _matches(job, run_attempt=run["run_attempt"])
        or job.get("check_run_url") != (
            f"https://api.github.com/repos/{REPOSITORY}/check-runs/{check_id}"
        )
    ):
        raise ValueError("Docker check is not bound to the exact run attempt.")
    return check_id


def admit_annotation(*, main_revision, run, jobs, check, annotations, job_log, now=None):
    """Admit only an authenticated GitHub Actions check attached to the exact job."""
    check_id = candidate_check_id(main_revision=main_revision, run=run, jobs=jobs)
    suite_id = run.get("check_suite_id")
    details_url = f"https://github.com/{REPOSITORY}/actions/runs/{run['id']}/job/{check_id}"
    if (
        type(suite_id) is not int or suite_id < 1
        or not _matches(check, id=check_id, name="docker", head_sha=main_revision,
                        details_url=details_url, status="completed", conclusion="success")
        or not _matches(check.get("check_suite"), id=suite_id)
        or not _matches(check.get("app"), id=GITHUB_ACTIONS_APP_ID, slug="github-actions")
    ):
        raise ValueError("Receipt check is not the trusted GitHub Actions Docker check.")
    ended = check.get("completed_at")
    if not isinstance(ended, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", ended,
    ):
        raise ValueError("Invalid receipt completion time.")
    age = (now or datetime.now(UTC)) - datetime.fromisoformat(ended)
    if not timedelta(0) <= age <= timedelta(days=14):
        raise ValueError("Receipt has expired or is future-dated.")
    output = check.get("output")
    if (not isinstance(annotations, list) or not 1 <= len(annotations) <= 100
            or not _matches(output, annotations_count=len(annotations))):
        raise ValueError("Incomplete check annotations.")
    matched = [entry for entry in annotations if _matches(entry, title=ANNOTATION_TITLE)]
    if len(matched) != 1 or not _matches(
        matched[0], path=ANNOTATION_PATH, start_line=1, end_line=1, annotation_level="notice",
    ):
        raise ValueError("Expected exactly one canonical candidate notice.")
    payload = matched[0].get("message")
    if (
        not isinstance(payload, str)
        or not payload.isascii()
        or not 1 <= len(payload) <= MAX_RECEIPT_BYTES
    ):
        raise ValueError("Invalid candidate notice length or encoding.")
    if not isinstance(job_log, bytes) or not 1 <= len(job_log) <= 16 * 1024 * 1024:
        raise ValueError("Incomplete Docker job log.")
    prefix = rb"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z )?"
    hashes = re.findall(
        rb"(?m)^" + prefix + rb"Hookstride production receipt SHA256: ([0-9a-f]{64})\r?$",
        job_log,
    )
    if hashes != [hashlib.sha256(payload.encode("ascii")).hexdigest().encode("ascii")]:
        raise ValueError("Check notice did not match the exact Docker job's receipt checksum.")
    receipt = json.loads(payload, object_pairs_hook=_unique_fields)
    if not isinstance(receipt, dict) or set(receipt) != {
        "schema_version", "repository", "branch", "revision", "run_id", "run_attempt", "image",
    }:
        raise ValueError("Unexpected candidate notice fields.")
    return _validate_receipt(receipt, main_revision, run)
