"""Read-only validation of a production candidate against trusted GitHub evidence."""

import hashlib
import io
import json
import re
import zipfile
from collections.abc import Mapping

REPOSITORY = "quarj0/webhook-reliability-api"
WORKFLOW_ID = 357343633
RECEIPT_NAME = "hookstride-production-candidate.json"
IMAGE = r"ghcr\.io/quarj0/hookstride-production-django@sha256:[0-9a-f]{64}"
REQUIRED_STEPS = {
    "Build and rehearse production isolation on disposable rootless engine",
    "Upload exact tested production candidate digest",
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


def admit_candidate(*, main_revision, run, jobs, artifact, archive):
    """Return only the pinned image after validating metadata and archive.

    The caller must retrieve run and attempt-specific jobs and the artifact
    from the authenticated /runs/{run_id}/attempts/{attempt}/jobs endpoint
    and the run's artifact endpoint for this repository. The caller must obtain
    main_revision independently from the trusted main ref. No caller-supplied
    uploads or repository-controlled files may be used as the trusted inputs.
    The result is not approval to apply migrations or route traffic.
    """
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
    for name in REQUIRED_STEPS:
        matches = [step for step in steps if _matches(step, name=name)]
        if len(matches) != 1 or not _matches(matches[0], status="completed", conclusion="success"):
            raise ValueError("Required candidate rehearsal or upload step did not pass.")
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
