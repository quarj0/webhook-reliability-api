"""Read-only selection of the current production API release from CI.

This module neither starts containers nor edits routing. The host must repeat
verification immediately before a separately gated cutover.
"""

import argparse
import json
import os
import re
import sys
from urllib.parse import urlencode

from production_candidate_admission import GO_IMAGES, IMAGE, REPOSITORY, WORKFLOW_ID
from verify_production_candidate import GitHub, verified_candidate, verified_go_candidate

SHA = re.compile(r"[a-f0-9]{40}")


def main_revision(client):
    ref = client.metadata("/git/ref/heads/main")
    obj = ref.get("object")
    if ref.get("ref") != "refs/heads/main" or not isinstance(obj, dict):
        raise ValueError("Unexpected main ref")
    revision = obj.get("sha")
    if obj.get("type") != "commit" or not isinstance(revision, str) or not SHA.fullmatch(revision):
        raise ValueError("Unexpected main revision")
    return revision


def latest_run(client, revision):
    query = urlencode({"head_sha": revision, "branch": "main", "event": "push", "per_page": 100})
    results = client.metadata(f"/actions/workflows/{WORKFLOW_ID}/runs?{query}")
    runs = results.get("workflow_runs")
    total = results.get("total_count")
    if not isinstance(runs, list) or type(total) is not int or total != len(runs):
        raise ValueError("Incomplete current-main CI evidence")
    if not runs:
        return None
    # Never fall back to an earlier passing duplicate while a newer run exists.
    ids = []
    for run in runs:
        if (
            not isinstance(run, dict)
            or type(run.get("id")) is not int or not 1 <= run["id"] < 10**20
            or run.get("workflow_id") != WORKFLOW_ID
            or run.get("path") != ".github/workflows/ci.yml"
            or run.get("head_sha") != revision or run.get("head_branch") != "main"
            or run.get("event") != "push"
            or any(not isinstance(run.get(key), dict) or run[key].get("full_name") != REPOSITORY
                   for key in ("repository", "head_repository"))
        ):
            raise ValueError("Unrelated run in current-main evidence")
        ids.append(run["id"])
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate CI evidence")
    return max(runs, key=lambda item: item["id"])


def discover(client, deployed, verify=verified_candidate):
    if not isinstance(deployed, str) or not SHA.fullmatch(deployed):
        raise ValueError("An exact deployed commit is required")
    revision = main_revision(client)
    if revision == deployed:
        return {"status": "current", "revision": revision}
    run = latest_run(client, revision)
    if run is None:
        return {"status": "waiting", "revision": revision}
    if run.get("status") != "completed":
        return {"status": "waiting", "revision": revision}
    if run.get("conclusion") != "success":
        return {"status": "ci-not-passed", "revision": revision}
    candidate = verify(client, run["id"])
    attempt = run.get("run_attempt")
    if (
        candidate.get("revision") != revision or candidate.get("run_id") != run["id"]
        or type(attempt) is not int or attempt < 1 or candidate.get("run_attempt") != attempt
        or not isinstance(candidate.get("image"), str)
        or not re.fullmatch(IMAGE, candidate["image"])
        or latest_run(client, revision) != run
        or main_revision(client) != revision
    ):
        raise ValueError("Current release evidence changed during selection")
    return {"status": "verified", **candidate}


def _verified_django_r2(client, run_id):
    return verified_candidate(client, run_id, require_r2=True)


def discover_runtime(client, deployed, *, verify_django=_verified_django_r2,
                     verify_go=verified_go_candidate):
    """Select all runtime images for one successful current-main attempt.

    This is admission evidence only. A caller must repeat discovery before
    migration, worker authority changes, or switching traffic. No old image
    or independently successful older run can fill a missing receipt.
    """
    if not isinstance(deployed, str) or not SHA.fullmatch(deployed):
        raise ValueError("An exact deployed commit is required")
    revision = main_revision(client)
    if revision == deployed:
        return {"status": "current", "revision": revision}
    run = latest_run(client, revision)
    if run is None or run.get("status") != "completed":
        return {"status": "waiting", "revision": revision}
    if run.get("conclusion") != "success":
        return {"status": "ci-not-passed", "revision": revision}
    run_id, attempt = run["id"], run.get("run_attempt")
    if type(attempt) is not int or not 1 <= attempt < 10**20:
        raise ValueError("Invalid release attempt")
    django = verify_django(client, run_id)
    go = verify_go(client, run_id)
    for item, expected_fields in (
        (django, {"revision", "run_id", "run_attempt", "image"}),
        (go, {"revision", "run_id", "run_attempt", "images"}),
    ):
        if (not isinstance(item, dict) or set(item) != expected_fields
                or item.get("revision") != revision
                or type(item.get("run_id")) is not int or item["run_id"] != run_id
                or type(item.get("run_attempt")) is not int or item["run_attempt"] != attempt):
            raise ValueError("Runtime receipts disagree on exact release identity")
    images = go["images"]
    if (not isinstance(django["image"], str) or not re.fullmatch(IMAGE, django["image"])
            or not isinstance(images, dict) or set(images) != set(GO_IMAGES)
            or any(not isinstance(images[role], str) or not re.fullmatch(pattern, images[role])
                   for role, pattern in GO_IMAGES.items())):
        raise ValueError("Incomplete or unqualified runtime image set")
    if latest_run(client, revision) != run or main_revision(client) != revision:
        raise ValueError("Current release evidence changed during runtime selection")
    return {"status": "verified", "revision": revision, "run_id": run_id,
            "run_attempt": attempt, "images": {"django": django["image"], **images}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deployed", help="Full SHA currently verified at the production origin")
    parser.add_argument("--runtime-set", action="store_true",
                        help="Require matching Django, Go and Go-egress R2 receipts")
    args = parser.parse_args()
    try:
        client = GitHub(os.environ.get("HOOKSTRIDE_GITHUB_READ_TOKEN"))
        select = discover_runtime if args.runtime_set else discover
        result = select(client, args.deployed)
    except (ValueError, OSError, TypeError, KeyError, AttributeError, UnicodeError):
        print("Automatic candidate selection refused; no host changes were made.", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
