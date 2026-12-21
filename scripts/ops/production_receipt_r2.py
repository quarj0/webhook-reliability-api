"""Store and fetch small private, exact-run Hookstride release receipts on R2."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from production_candidate_admission import (
    GO_HASH_MARKER,
    MAX_RECEIPT_BYTES,
    RECEIPT_HASH_MARKER,
    REPOSITORY,
    _unique_fields,
    _validate_receipt,
    validate_go_receipt,
)

BUCKET = "hookstride-production-receipts"
ENDPOINT = re.compile(r"https://[0-9a-f]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com")
REVISION = re.compile(r"[0-9a-f]{40}")
RUN_NUMBER = re.compile(r"[1-9][0-9]{0,19}")


def object_key(revision, run_id, attempt, *, kind="django"):
    if (
        not isinstance(revision, str)
        or not REVISION.fullmatch(revision)
        or any(type(i) is not int or not RUN_NUMBER.fullmatch(str(i)) for i in (run_id, attempt))
    ):
        raise ValueError("Invalid R2 receipt identity.")
    filenames = {"django": "candidate.json", "go": "go-images.json"}
    if kind not in filenames:
        raise ValueError("Invalid R2 receipt kind.")
    return f"production-receipts/v1/{REPOSITORY}/{revision}/{run_id}/{attempt}/{filenames[kind]}"


class ReleaseBucket:
    def __init__(self, endpoint, bucket, access_key, secret, role):
        if not isinstance(endpoint, str) or not ENDPOINT.fullmatch(endpoint) or bucket != BUCKET:
            raise ValueError("A separate private R2 release bucket is required.")
        if not re.fullmatch(r"[0-9A-Za-z]{32}", access_key or ""):
            raise ValueError("Invalid scoped R2 access key ID.")
        if not isinstance(secret, str) or len(secret) != 64 or not secret.isascii():
            raise ValueError("Invalid scoped R2 secret.")
        if any(ch.isspace() for ch in secret) or role not in {"READ", "WRITE"}:
            raise ValueError("Invalid scoped R2 credential.")
        self.endpoint, self.role = endpoint, role
        self.env = {
            "PATH": os.environ["PATH"],
            "AWS_ACCESS_KEY_ID": access_key,
            "AWS_SECRET_ACCESS_KEY": secret,
            "AWS_CONFIG_FILE": os.devnull,
            "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_REQUEST_CHECKSUM_CALCULATION": "when_required",
            "AWS_RESPONSE_CHECKSUM_VALIDATION": "when_required",
            "AWS_MAX_ATTEMPTS": "2",
            "AWS_PAGER": "",
        }

    @classmethod
    def from_env(cls, role):
        return cls(
            os.environ.get("HOOKSTRIDE_RELEASE_R2_ENDPOINT"),
            os.environ.get("HOOKSTRIDE_RELEASE_R2_BUCKET"),
            os.environ.get(f"HOOKSTRIDE_RELEASE_R2_{role}_ACCESS_KEY_ID"),
            os.environ.get(f"HOOKSTRIDE_RELEASE_R2_{role}_SECRET_ACCESS_KEY"),
            role,
        )

    def _aws(self, operation, key, extra):
        try:
            subprocess.run(
                [
                    "aws", "--endpoint-url", self.endpoint, "--region", "auto",
                    "--no-cli-pager", "s3api", operation, "--bucket", BUCKET, "--key", key,
                    *extra,
                ],
                env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=60, check=True,
            )
        except (OSError, subprocess.SubprocessError):
            raise ValueError(f"Private R2 receipt {operation} failed.") from None

    def publish(self, revision, run_id, attempt, data, *, kind="django"):
        if self.role != "WRITE":
            raise ValueError("R2 writer credentials required.")
        if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_RECEIPT_BYTES:
            raise ValueError("Empty or oversized release receipt.")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            path.write_bytes(data)
            self._aws(
                "put-object", object_key(revision, run_id, attempt, kind=kind),
                ["--if-none-match", "*", "--content-type", "application/json", "--body", str(path)],
            )

    def read(self, revision, run_id, attempt, *, kind="django"):
        if self.role != "READ":
            raise ValueError("R2 reader credentials required.")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            self._aws(
                "get-object", object_key(revision, run_id, attempt, kind=kind),
                ["--range", f"bytes=0-{MAX_RECEIPT_BYTES}", str(path)],
            )
            with path.open("rb") as stream:
                data = stream.read(MAX_RECEIPT_BYTES + 1)
        if not 1 <= len(data) <= MAX_RECEIPT_BYTES:
            raise ValueError("Empty or oversized release receipt.")
        return data


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("django", "go"), default="django")
    kind = parser.parse_args().kind
    revision = os.environ.get("GITHUB_SHA", "")
    run = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_REF") != "refs/heads/main"
        or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
        or not RUN_NUMBER.fullmatch(run)
        or not RUN_NUMBER.fullmatch(attempt)
    ):
        raise SystemExit("R2 release writes require an exact main CI push.")
    run_id, attempt_id = int(run), int(attempt)
    object_key(revision, run_id, attempt_id)
    filename = (
        "hookstride-production-go-images.json" if kind == "go"
        else "hookstride-production-candidate.json"
    )
    path = Path(os.environ["RUNNER_TEMP"]) / filename
    with path.open("rb") as stream:
        data = stream.read(MAX_RECEIPT_BYTES + 1)
    if not 1 <= len(data) <= MAX_RECEIPT_BYTES:
        raise SystemExit("Empty or oversized release receipt.")
    receipt = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields)
    identity = {"id": run_id, "run_attempt": attempt_id}
    if kind == "go":
        validate_go_receipt(receipt, revision, identity)
        marker = GO_HASH_MARKER
    else:
        _validate_receipt(receipt, revision, identity)
        marker = RECEIPT_HASH_MARKER
    ReleaseBucket.from_env("WRITE").publish(revision, run_id, attempt_id, data, kind=kind)
    print(marker.decode("ascii") + hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
