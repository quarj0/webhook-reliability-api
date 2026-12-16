"""Fetch and verify an exact production candidate without touching the host runtime."""

import argparse
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from production_candidate_admission import (
    MAX_ARCHIVE_BYTES,
    REPOSITORY,
    admit_candidate,
    admit_go_r2_candidate,
    admit_r2_candidate,
    go_r2_job_id,
    r2_job_id,
    select_receipt_transport,
)
from production_receipt_r2 import ReleaseBucket

API = f"https://api.github.com/repos/{REPOSITORY}"
MAX_METADATA_BYTES = 4 * 1024 * 1024
ID = re.compile(r"[1-9][0-9]{0,19}")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _positive(value):
    if type(value) is not int or not ID.fullmatch(str(value)):
        raise ValueError("Invalid GitHub run, attempt, or artifact ID.")
    return value


def _read(response, limit):
    data = response.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("GitHub returned empty or oversized evidence.")
    return data


class GitHub:
    def __init__(self, token):
        if not token or any(ch.isspace() for ch in token):
            raise ValueError("A scoped GitHub read token is required.")
        self.token = token
        self.opener = build_opener(NoRedirects())

    def _api_request(self, path):
        return Request(API + path, headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "hookstride-candidate-verifier",
        })

    def metadata(self, path):
        with self.opener.open(self._api_request(path), timeout=15) as response:
            value = json.loads(_read(response, MAX_METADATA_BYTES))
        if not isinstance(value, dict):
            raise ValueError("GitHub returned malformed evidence.")
        return value

    def archive(self, artifact_id):
        return self._download(f"/actions/artifacts/{_positive(artifact_id)}/zip", MAX_ARCHIVE_BYTES)

    def job_log(self, job_id):
        return self._download(f"/actions/jobs/{_positive(job_id)}/logs", 16 * 1024 * 1024)

    def _download(self, path, limit):
        request = self._api_request(path)
        try:
            with self.opener.open(request, timeout=15):
                raise ValueError("GitHub did not redirect the evidence download.")
        except HTTPError as exc:
            with exc:
                url = exc.headers.get("Location")
                if exc.code != 302 or not url:
                    raise ValueError("GitHub did not authorize the evidence download.") from None
        target = urlsplit(url)
        host = target.hostname or ""
        if (
            target.scheme != "https" or target.username is not None or target.password is not None
            or target.port not in (None, 443) or target.fragment
            or not host.endswith((".blob.core.windows.net", ".actions.githubusercontent.com"))
        ):
            raise ValueError("GitHub returned an unsupported artifact download host.")
        # New uncredentialed request; neither hop may follow another redirect.
        with self.opener.open(Request(url), timeout=15) as response:
            return _read(response, limit)


def _single_page(data, name):
    entries = data.get(name)
    if not isinstance(entries, list) or len(entries) != data.get("total_count"):
        raise ValueError("Incomplete GitHub evidence.")
    return entries


def verified_candidate(client, run_id, release_bucket=None, *, require_r2=False):
    run_id = _positive(run_id)
    run = client.metadata(f"/actions/runs/{run_id}")
    if run.get("id") != run_id:
        raise ValueError("GitHub returned the wrong run.")
    attempt = _positive(run.get("run_attempt"))
    ref = client.metadata("/git/ref/heads/main")
    if ref.get("ref") != "refs/heads/main" or ref.get("object", {}).get("type") != "commit":
        raise ValueError("GitHub returned the wrong main reference.")
    revision = ref["object"].get("sha")
    if run.get("head_sha") != revision or run.get("conclusion") != "success":
        raise ValueError("The run was not successful at the current main revision.")
    jobs = _single_page(client.metadata(
        f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
    ), "jobs")
    if select_receipt_transport(main_revision=revision, run=run, jobs=jobs) == "r2":
        bucket = release_bucket or ReleaseBucket.from_env("READ")
        job_id = r2_job_id(main_revision=revision, run=run, jobs=jobs)
        image = admit_r2_candidate(
            main_revision=revision, run=run, jobs=jobs,
            data=bucket.read(revision, run_id, attempt), log=client.job_log(job_id),
        )
    else:
        if require_r2:
            raise ValueError("Managed production rollout requires an R2 receipt.")
        name = f"hookstride-production-candidate-{run_id}-{attempt}"
        query = urlencode({"name": name, "per_page": 100})
        artifacts = _single_page(client.metadata(
            f"/actions/runs/{run_id}/artifacts?{query}"
        ), "artifacts")
        if len(artifacts) != 1 or artifacts[0].get("name") != name:
            raise ValueError("Expected exactly one candidate artifact for this attempt.")
        artifact = artifacts[0]
        archive = client.archive(_positive(artifact.get("id")))
        image = admit_candidate(
            main_revision=revision, run=run, jobs=jobs, artifact=artifact, archive=archive,
        )
    if client.metadata(f"/actions/runs/{run_id}") != run:
        raise ValueError("GitHub run changed while verifying the candidate.")
    if client.metadata("/git/ref/heads/main") != ref:
        raise ValueError("Main moved while verifying the candidate.")
    return {"revision": revision, "run_id": run_id, "run_attempt": attempt, "image": image}


def verified_go_candidate(client, run_id, release_bucket=None):
    """Require current successful main and separately authenticated Go evidence."""
    run_id = _positive(run_id)
    run = client.metadata(f"/actions/runs/{run_id}")
    if run.get("id") != run_id:
        raise ValueError("GitHub returned the wrong run.")
    attempt = _positive(run.get("run_attempt"))
    ref = client.metadata("/git/ref/heads/main")
    if ref.get("ref") != "refs/heads/main" or ref.get("object", {}).get("type") != "commit":
        raise ValueError("GitHub returned the wrong main reference.")
    revision = ref["object"].get("sha")
    jobs = _single_page(client.metadata(
        f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
    ), "jobs")
    job_id = go_r2_job_id(main_revision=revision, run=run, jobs=jobs)
    bucket = release_bucket or ReleaseBucket.from_env("READ")
    images = admit_go_r2_candidate(
        main_revision=revision, run=run, jobs=jobs,
        data=bucket.read(revision, run_id, attempt, kind="go"), log=client.job_log(job_id),
    )
    if client.metadata(f"/actions/runs/{run_id}") != run:
        raise ValueError("GitHub run changed while verifying the Go candidate.")
    if client.metadata("/git/ref/heads/main") != ref:
        raise ValueError("Main moved while verifying the Go candidate.")
    return {"revision": revision, "run_id": run_id, "run_attempt": attempt, "images": images}


def verified_runtime_candidate(client, run_id, release_bucket=None):
    """Admit the entire persistent runtime set from one exact successful main run."""
    run_id = _positive(run_id)
    run = client.metadata(f"/actions/runs/{run_id}")
    if run.get("id") != run_id:
        raise ValueError("GitHub returned the wrong run.")
    attempt = _positive(run.get("run_attempt"))
    ref = client.metadata("/git/ref/heads/main")
    if ref.get("ref") != "refs/heads/main" or ref.get("object", {}).get("type") != "commit":
        raise ValueError("GitHub returned the wrong main reference.")
    revision = ref["object"].get("sha")
    jobs = _single_page(client.metadata(
        f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
    ), "jobs")
    if select_receipt_transport(main_revision=revision, run=run, jobs=jobs) != "r2":
        raise ValueError("Complete production runtime requires R2 receipts.")
    django_job = r2_job_id(main_revision=revision, run=run, jobs=jobs)
    go_job = go_r2_job_id(main_revision=revision, run=run, jobs=jobs)
    if django_job != go_job:
        raise ValueError("Runtime images were not built in the same verified CI job.")
    bucket = release_bucket or ReleaseBucket.from_env("READ")
    log = client.job_log(django_job)
    image = admit_r2_candidate(
        main_revision=revision, run=run, jobs=jobs,
        data=bucket.read(revision, run_id, attempt), log=log,
    )
    images = admit_go_r2_candidate(
        main_revision=revision, run=run, jobs=jobs,
        data=bucket.read(revision, run_id, attempt, kind="go"), log=log,
    )
    if client.metadata(f"/actions/runs/{run_id}") != run:
        raise ValueError("GitHub run changed while verifying the runtime set.")
    if client.metadata("/git/ref/heads/main") != ref:
        raise ValueError("Main moved while verifying the runtime set.")
    return {
        "revision": revision, "run_id": run_id, "run_attempt": attempt,
        "image": image, "images": {"django": image, **images},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=int)
    parser.add_argument("--kind", choices=("django", "go", "runtime"), default="django")
    args = parser.parse_args()
    try:
        client = GitHub(os.environ.get("HOOKSTRIDE_GITHUB_READ_TOKEN"))
        if args.kind == "runtime":
            result = verified_runtime_candidate(client, args.run_id)
        elif args.kind == "go":
            result = verified_go_candidate(client, args.run_id)
        else:
            result = verified_candidate(client, args.run_id)
    except (ValueError, OSError, TypeError, KeyError, AttributeError, UnicodeError):
        print("Candidate verification refused; no host changes were made.", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
