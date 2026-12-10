"""Create a digest-only receipt for an exact Hookstride production CI attempt."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

REPOSITORY = "quarj0/webhook-reliability-api"
IMAGE = "ghcr.io/quarj0/hookstride-production-django"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
POSITIVE = re.compile(r"[1-9][0-9]{0,19}")


def build_receipt(env, checkout_sha, push_output):
    """Bind the registry response to a same-repository, exact main push."""
    revision = env.get("GITHUB_SHA", "")
    run = env.get("GITHUB_RUN_ID", "")
    attempt = env.get("GITHUB_RUN_ATTEMPT", "")
    if (
        env.get("GITHUB_REPOSITORY") != REPOSITORY
        or env.get("GITHUB_EVENT_NAME") != "push"
        or env.get("GITHUB_REF") != "refs/heads/main"
        or not SHA.fullmatch(revision)
        or checkout_sha != revision
        or not POSITIVE.fullmatch(run)
        or not POSITIVE.fullmatch(attempt)
    ):
        raise ValueError("Not an exact production main CI attempt.")
    tag = f"ci-{revision}-{run}-{attempt}"
    lines = re.findall(
        rf"^{re.escape(tag)}: digest: (sha256:[0-9a-f]{{64}}) size: [1-9][0-9]*$",
        push_output,
        re.MULTILINE,
    )
    if len(lines) != 1 or not DIGEST.fullmatch(lines[0]):
        raise ValueError("Registry did not confirm one digest for this CI attempt.")
    return {
        "schema_version": 1,
        "repository": REPOSITORY,
        "branch": "main",
        "revision": revision,
        "run_id": int(run),
        "run_attempt": int(attempt),
        "image": f"{IMAGE}@{lines[0]}",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("push_output", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    checkout = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD"], text=True, timeout=15
    ).strip()
    try:
        result = build_receipt(os.environ, checkout, args.push_output.read_text())
    except ValueError as exc:
        parser.error(str(exc))
    with args.receipt.open("x", encoding="utf-8") as receipt:
        receipt.write(json.dumps(result, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
