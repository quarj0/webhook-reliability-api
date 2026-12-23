"""Read-only bridge publication evidence retrieval from GitHub.

This is a review/rehearsal helper, not a production admission path. It never
writes R2, changes host state, or treats an artifact as deployment authority.
"""

import hashlib
import io
import zipfile
from urllib.parse import urlencode

from production_candidate_admission import (
    MAX_ARCHIVE_BYTES,
    MAX_RECEIPT_BYTES,
    _matches,
)
from production_legacy_bridge_publication_evidence import verify_publication
from verify_production_candidate import _positive, _single_page

FILENAME = "legacy-bridge-publication.json"


def read_archive(archive, expected_digest):
    if (
        not isinstance(archive, bytes) or not 1 <= len(archive) <= MAX_ARCHIVE_BYTES
        or expected_digest != "sha256:" + hashlib.sha256(archive).hexdigest()
    ):
        raise ValueError("Publication artifact digest or size mismatch.")
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as packaged:
            members = packaged.infolist()
            if (
                len(members) != 1 or members[0].filename != FILENAME
                or not 1 <= members[0].file_size <= MAX_RECEIPT_BYTES
            ):
                raise ValueError("Unexpected publication artifact contents.")
            with packaged.open(members[0]) as stream:
                data = stream.read(MAX_RECEIPT_BYTES + 1)
            if len(data) != members[0].file_size:
                raise ValueError("Publication artifact length mismatch.")
            return data
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError) as exc:
        raise ValueError("Unreadable publication artifact.") from exc


def retrieve_publication(client, *, reviewed_revision, workflow_id, run_id, attempt):
    run_id, attempt = _positive(run_id), _positive(attempt)
    workflow_id = _positive(workflow_id)
    run_path = f"/actions/runs/{run_id}"
    jobs_path = f"{run_path}/attempts/{attempt}/jobs?per_page=100"
    name = f"legacy-bridge-publication-{run_id}-{attempt}"
    artifacts_path = f"{run_path}/artifacts?" + urlencode({"name": name, "per_page": 100})
    run = client.metadata(run_path)
    jobs_page = client.metadata(jobs_path)
    artifacts_page = client.metadata(artifacts_path)
    jobs = _single_page(jobs_page, "jobs")
    artifacts = _single_page(artifacts_page, "artifacts")
    publish_jobs = [job for job in jobs if _matches(job, name="publish")]
    if len(publish_jobs) != 1 or len(artifacts) != 1:
        raise ValueError("Expected one publication job and one exact artifact.")
    artifact = artifacts[0]
    if not _matches(artifact, name=name, expired=False) or not _matches(
        artifact.get("workflow_run"), id=run_id, head_sha=reviewed_revision,
    ):
        raise ValueError("Artifact does not match reviewed publication run.")
    artifact_id = _positive(artifact.get("id"))
    job_id = _positive(publish_jobs[0].get("id"))
    data = read_archive(client.archive(artifact_id), artifact.get("digest"))
    result = verify_publication(
        reviewed_revision=reviewed_revision, workflow_id=workflow_id,
        run_id=run_id, attempt=attempt, run=run, jobs=jobs,
        data=data, log=client.job_log(job_id),
    )
    if (
        client.metadata(run_path) != run or client.metadata(jobs_path) != jobs_page
        or client.metadata(artifacts_path) != artifacts_page
    ):
        raise ValueError("Publication evidence changed during verification.")
    return result
