"""One-time historical Release 2 receipt audit, never candidate admission.

The pinned predecessor is the observed legacy image, not current main.
Only read GitHub and the existing R2 reader. Do not install this in the
rollout controller or use its output to authorize a route or schema change.
"""

import hashlib
import json
import os
import sys

from production_candidate_admission import (
    admit_r2_candidate,
    r2_job_id,
    select_receipt_transport,
)
from production_receipt_r2 import ReleaseBucket
from verify_production_candidate import GitHub, _single_page

REVISION = "4552257e5bde3a27531fddf874589ad0f4b36532"
RUN = 49189382812
ATTEMPT = 1
JOB = 151323146947
IMAGE = (
    "ghcr.io/quarj0/hookstride-production-django@sha256:"
    "8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
)
RECEIPT_SHA256 = "8ae4c5f1f382a887689892888721d96af7b8c301dd3cd905badbe0c19b4c5812"


def audit(client, bucket):
    run_path = f"/actions/runs/{RUN}"
    jobs_path = f"{run_path}/attempts/{ATTEMPT}/jobs?per_page=100"
    run = client.metadata(run_path)
    if (
        type(run.get("id")) is not int or run["id"] != RUN
        or type(run.get("run_attempt")) is not int or run["run_attempt"] != ATTEMPT
    ):
        raise ValueError("Historical run or attempt changed.")
    job_page = client.metadata(jobs_path)
    jobs = _single_page(job_page, "jobs")
    # Reuse only pure evidence validators, never the current-main verifier.
    # Their revision parameter is the exact historical main push here.
    if (
        select_receipt_transport(main_revision=REVISION, run=run, jobs=jobs) != "r2"
        or r2_job_id(main_revision=REVISION, run=run, jobs=jobs) != JOB
    ):
        raise ValueError("Historical receipt transport or job mismatch.")
    data = bucket.read(REVISION, RUN, ATTEMPT)
    if hashlib.sha256(data).hexdigest() != RECEIPT_SHA256:
        raise ValueError("Historical receipt differs from reviewed checksum.")
    image = admit_r2_candidate(
        main_revision=REVISION, run=run, jobs=jobs, data=data, log=client.job_log(JOB),
    )
    if image != IMAGE:
        raise ValueError("Historical image differs from reviewed predecessor.")
    if client.metadata(run_path) != run or client.metadata(jobs_path) != job_page:
        raise ValueError("Historical evidence changed during audit.")
    return {
        "kind": "historical-receipt-audit-only",
        "deployment_authorized": False,
        "revision": REVISION,
        "run_id": RUN,
        "run_attempt": ATTEMPT,
        "job_id": JOB,
        "image": image,
        "receipt_sha256": RECEIPT_SHA256,
    }


def main():
    if len(sys.argv) != 1:
        print("Historical audit takes no arguments.", file=sys.stderr)
        return 1
    try:
        result = audit(
            GitHub(os.environ.get("HOOKSTRIDE_GITHUB_READ_TOKEN")),
            ReleaseBucket.from_env("READ"),
        )
    except (ValueError, OSError, TypeError, KeyError, AttributeError, UnicodeError):
        print("Historical receipt audit refused; no host changes made.", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
