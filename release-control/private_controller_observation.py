"""GitHub-hosted private-control native read-only observation adapter."""

# ruff: noqa: E501 -- fixed reviewed API/command strings
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from observe_private_registry import (
    CONTROL,
    ENDPOINT,
    MARKER,
    MARKER_DIGEST,
    PACKAGE,
    deny_anonymous,
    pages,
    unique,
)

SOURCE = "quarj0/webhook-reliability-api"
WORKFLOW = ".github/workflows/private-bridge-observer.yml"
PARTIAL_ID = 1847611225
PARTIAL_DIGEST = "sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SHA = re.compile(r"[0-9a-f]{40}")


def require(condition):
    if not condition:
        raise ValueError("Private native observer refused")


def gh(path, paginate=False):
    token = os.environ["GH_TOKEN"]
    args = ["gh", "api"]
    if paginate:
        args.append("--paginate")
    args.append(path)
    return subprocess.check_output(
        args,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "GH_TOKEN": token},
    )


def verify_context(control, source, tools):
    require(all(SHA.fullmatch(s) for s in (control, source, tools)))
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")
    require(os.environ.get("GITHUB_REPOSITORY") == CONTROL)
    require(os.environ.get("GITHUB_REF") == "refs/heads/main")
    require(
        os.environ.get("GITHUB_SHA") == control and os.environ.get("GITHUB_WORKFLOW_SHA") == control
    )
    require(os.environ.get("GITHUB_WORKFLOW_REF") == f"{CONTROL}/{WORKFLOW}@refs/heads/main")
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch")
    require(
        os.environ.get("GITHUB_ACTOR") == "quarj0"
        and os.environ.get("GITHUB_TRIGGERING_ACTOR") == "quarj0"
    )
    require(os.environ.get("GITHUB_JOB") == "private-bridge-observer")
    repo = json.loads(gh(f"repos/{CONTROL}"), object_pairs_hook=unique)
    require(repo["full_name"] == CONTROL and repo["private"] is True and repo["fork"] is False)
    ref = json.loads(gh(f"repos/{CONTROL}/git/ref/heads/main"), object_pairs_hook=unique)
    require(ref["object"]["sha"] == control)
    # Public source ref: no private workflow token sent to source repository.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    value = (
        subprocess.check_output(
            [
                "git",
                "-c",
                "credential.helper=",
                "ls-remote",
                "--exit-code",
                f"https://github.com/{SOURCE}.git",
                "refs/heads/main",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        .decode()
        .strip()
    )
    require(value == f"{source}\trefs/heads/main")


def inventory(count):
    meta = json.loads(gh(ENDPOINT), object_pairs_hook=unique)
    require(
        meta["name"] == "hookstride-production-django-legacy-bridge"
        and meta["visibility"] == "private"
        and meta["repository"]["full_name"] == CONTROL
        and meta["repository"]["private"] is True
        and meta["version_count"] == count
    )
    records = pages(gh(ENDPOINT + "/versions?per_page=100", paginate=True))
    require(len(records) == count)
    normalized = []
    for record in records:
        tags = record["metadata"]["container"]["tags"]
        require(type(record["id"]) is int and record["id"] > 0 and DIGEST.fullmatch(record["name"]))
        require(isinstance(tags, list) and all(isinstance(t, str) for t in tags))
        normalized.append({"id": record["id"], "name": record["name"], "tags": sorted(tags)})
    require(len({r["id"] for r in normalized}) == count)
    return {
        "package": PACKAGE,
        "visibility": "private",
        "repository": CONTROL,
        "versions": sorted(normalized, key=lambda x: x["id"]),
    }


def require_prior(doc, mode, digest, tag):
    records = doc["versions"]
    partial = {"id": PARTIAL_ID, "name": PARTIAL_DIGEST, "tags": []}
    require(records.count(partial) == 1)
    marker = [
        r
        for r in records
        if r["id"] != PARTIAL_ID and r["name"] == MARKER_DIGEST and r["tags"] == [MARKER]
    ]
    require(len(marker) == 1)
    if mode == "metadata":
        require(len(records) == 2)
    else:
        require(len(records) == 3 and DIGEST.fullmatch(digest))
        require(re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", tag))
        new = [r for r in records if r["name"] == digest and r["tags"] == [tag]]
        require(len(new) == 1 and new[0] not in marker and new[0] != partial)


def observe(mode, control, source, tools, digest, tag, base_manifest, base_config):
    require(mode in {"metadata", "bridge-proof"})
    verify_context(control, source, tools)
    count = 2 if mode == "metadata" else 3
    before = inventory(count)
    require_prior(before, mode, digest, tag)
    known = MARKER if mode == "metadata" else digest
    require(deny_anonymous(known))
    proof = None
    if mode == "bridge-proof":
        from bridge_only_runtime_observation import metadata, verify_runtime

        require(base_manifest is not None and base_config is not None)
        with tempfile.TemporaryDirectory() as directory:
            proof = verify_runtime(
                digest, metadata(base_manifest), metadata(base_config), Path(directory)
            )
    else:
        require(not digest and not tag and base_manifest is None and base_config is None)
    require(inventory(count) == before)
    verify_context(control, source, tools)
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    require(re.fullmatch(r"[1-9][0-9]{0,19}", run) and re.fullmatch(r"[1-9][0-9]{0,9}", attempt))
    return {
        "schema_version": 1,
        "kind": "private-bridge-native-observation-v1",
        "repository": CONTROL,
        "control_revision": control,
        "source_revision": source,
        "tools_revision": tools,
        "workflow": WORKFLOW,
        "run_id": int(run),
        "run_attempt": int(attempt),
        "mode": mode,
        "inventory": before,
        "anonymous_denied": True,
        "acl_reviewed": False,
        "observed_at": datetime.now(UTC).isoformat(),
        "bridge_proof": proof,
        "deployment_authorized": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode", choices=("metadata", "bridge-proof"), required=True)
    for field in ("control", "source", "tools"):
        p.add_argument("--" + field, required=True)
    p.add_argument("--digest", default="")
    p.add_argument("--tag", default="")
    p.add_argument("--base-manifest", type=Path)
    p.add_argument("--base-config", type=Path)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / "scripts" / "ops"))
        doc = observe(
            a.mode, a.control, a.source, a.tools, a.digest, a.tag, a.base_manifest, a.base_config
        )
        raw = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        fd = os.open(a.output, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        print(
            "Hookstride private bridge observer evidence SHA256:", hashlib.sha256(raw).hexdigest()
        )
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("Private native observer refused; no package or host write.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
