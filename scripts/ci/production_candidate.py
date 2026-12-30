"""Create a digest-only receipt for an exact Hookstride production CI attempt."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

REPOSITORY = "quarj0/webhook-reliability-api"
IMAGE = "ghcr.io/quarj0/hookstride-production-django"
GO_IMAGES = {
    "go": "ghcr.io/quarj0/hookstride-production-go",
    "go_egress": "ghcr.io/quarj0/hookstride-production-go-egress",
}
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
POSITIVE = re.compile(r"[1-9][0-9]{0,19}")


def _identity(env, checkout_sha):
    """Bind production image evidence to a same-repository, exact main push."""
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
    return revision, int(run), int(attempt)


def _registry_digest(tag, push_output):
    lines = re.findall(
        rf"^{re.escape(tag)}: digest: (sha256:[0-9a-f]{{64}}) size: [1-9][0-9]*$",
        push_output,
        re.MULTILINE,
    )
    if len(lines) != 1 or not DIGEST.fullmatch(lines[0]):
        raise ValueError("Registry did not confirm one digest for this CI attempt.")
    return lines[0]


def build_receipt(env, checkout_sha, push_output):
    """Preserve the installed Django receipt contract unchanged."""
    revision, run, attempt = _identity(env, checkout_sha)
    tag = f"ci-{revision}-{run}-{attempt}"
    return {
        "schema_version": 1,
        "repository": REPOSITORY,
        "branch": "main",
        "revision": revision,
        "run_id": run,
        "run_attempt": attempt,
        "image": f"{IMAGE}@{_registry_digest(tag, push_output)}",
    }


def build_go_receipt(env, checkout_sha, push_outputs):
    """Create a separate, complete Go image-set receipt without changing v1."""
    revision, run, attempt = _identity(env, checkout_sha)
    if set(push_outputs) != set(GO_IMAGES):
        raise ValueError("Both Go runtime and egress registry responses are required.")
    images = {}
    for role, repository in GO_IMAGES.items():
        # Role-specific tags also prevent an accidental exchange of push logs.
        tag = f"ci-{revision}-{run}-{attempt}-{role}"
        images[role] = f"{repository}@{_registry_digest(tag, push_outputs[role])}"
    return {
        "schema_version": 1,
        "kind": "go-runtime-image-set",
        "repository": REPOSITORY,
        "branch": "main",
        "revision": revision,
        "run_id": run,
        "run_attempt": attempt,
        "images": images,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("push_output", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--go-egress-push-output", type=Path)
    args = parser.parse_args()
    checkout = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD"], text=True, timeout=15
    ).strip()
    try:
        if args.go_egress_push_output is None:
            result = build_receipt(os.environ, checkout, args.push_output.read_text())
        else:
            result = build_go_receipt(os.environ, checkout, {
                "go": args.push_output.read_text(),
                "go_egress": args.go_egress_push_output.read_text(),
            })
    except ValueError as exc:
        parser.error(str(exc))
    with args.receipt.open("x", encoding="utf-8") as receipt:
        receipt.write(json.dumps(result, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
