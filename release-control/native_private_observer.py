"""Verify evidence using authenticated GitHub REST reads, not submitted JSON.

Run only in the separately reviewed local verifier context, with its own
existing GitHub authentication. No workflow dispatch, token extraction,
registry operation, artifact extraction, or signing authority.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import UTC, datetime, timedelta

REPO = "quarj0/hookstride-private-release-control"
SOURCE_REPO = "quarj0/webhook-reliability-api"
WORKFLOW = ".github/workflows/private-bridge-observer.yml"
JOB = "private-bridge-observer"
PACKAGE = "ghcr.io/quarj0/hookstride-production-django-legacy-bridge"
CONFIG = "sha256:42c760e9a034b81af7d979005b0138ece26820f7069c0c9fff84afaf4396f52c"
BASE_CONFIG = "sha256:e93c973377c3d9dd0a0ec1838a0081b60ec4db7b657ba04647073381d5468626"
BASE_DIFF_HASH = "417c562df8535efc0371d4c0312072c741d554be93a2d66de311ac72e05022b3"
BASE_IMAGE = (
    "ghcr.io/quarj0/hookstride-production-django@"
    "sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d"
)
RECIPE_REVISION = "7664b0fde995856835c5ee3c2163a901cccc5b3d"
RECIPE_SHA256 = "4dfb2f874585553cb295812b77217cc6962c0450465c2d8f09f87ae8a25d660a"
SHA = re.compile(r"[a-f0-9]{40}")
HASH = re.compile(r"[a-f0-9]{64}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
JSON_MAX = 2 * 1024 * 1024
LOG_MAX = 8 * 1024 * 1024
ZIP_MAX = 256 * 1024
EVIDENCE_MAX = 64 * 1024


def require(condition):
    if not condition:
        raise ValueError("Native private observer evidence refused")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(doc):
    return json.dumps(
        doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def no_duplicates(pairs):
    doc = {}
    for key, value in pairs:
        require(key not in doc)
        doc[key] = value
    return doc


def parse(raw):
    require(0 < len(raw) <= JSON_MAX)
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=no_duplicates,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")),
    )


def utc(text):
    require(
        isinstance(text, str)
        and len(text) <= 40
        and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)",
            text,
        )
    )
    result = datetime.fromisoformat(text.replace("Z", "+00:00"))
    require(result.utcoffset() == timedelta(0))
    return result


def posint(value):
    return type(value) is int and 0 < value < 2**63


class GitHub:
    """Read-only authenticated GitHub CLI; never invoke shell or token API."""

    def read(self, path, maximum=JSON_MAX):
        require(path.startswith(("/repos/", "/user")) and "\n" not in path)
        # Use the pre-existing local credential store, not ambient GH_TOKEN/
        # proxies or options. Do not print stdout or stderr from GitHub CLI.
        env = {
            "HOME": os.environ["HOME"],
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
        }
        with tempfile.TemporaryFile() as output:
            # Bound output at OS level; disallow child stdout growth beyond
            # caller cap. On Linux preexec uses a single-threaded CLI process.
            import resource

            def limit_output():
                resource.setrlimit(resource.RLIMIT_FSIZE, (maximum + 1, maximum + 1))

            subprocess.run(
                [
                    "gh",
                    "api",
                    "--hostname",
                    "github.com",
                    "--method",
                    "GET",
                    "-H",
                    "Accept: application/vnd.github+json",
                    "-H",
                    "X-GitHub-Api-Version: 2022-11-28",
                    path,
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=60,
                preexec_fn=limit_output,
            )
            output.seek(0)
            raw = output.read(maximum + 1)
        require(0 < len(raw) <= maximum)
        return raw

    def doc(self, path):
        return parse(self.read(path))


def validate_inventory(inventory):
    require(
        isinstance(inventory, dict)
        and set(inventory) == {"package", "visibility", "repository", "versions"}
        and inventory["package"] == PACKAGE
        and inventory["visibility"] == "private"
        and inventory["repository"] == REPO
    )
    records = inventory["versions"]
    require(isinstance(records, list) and len(records) in (2, 3))
    ids = []
    tags = []
    for row in records:
        require(
            isinstance(row, dict)
            and set(row) == {"id", "name", "tags"}
            and posint(row["id"])
            and isinstance(row["name"], str)
            and DIGEST.fullmatch(row["name"])
            and isinstance(row["tags"], list)
            and all(isinstance(t, str) and 0 < len(t) <= 128 for t in row["tags"])
        )
        ids.append(row["id"])
        tags.extend(row["tags"])
        require(row["tags"] == sorted(set(row["tags"])))
    require(ids == sorted(set(ids)) and len(tags) == len(set(tags)))
    require(
        {
            "id": 1847611225,
            "name": "sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8",
            "tags": [],
        }
        in records
    )
    marker = [r for r in records if r["tags"] == ["initialize-1798282828-142006808890745652267951"]]
    require(
        len(marker) == 1
        and marker[0]["name"]
        == "sha256:5243dac905c05c74da72a817f3f18d58a05542bbf06d5c5a569607c89b8bc8bd"
    )
    if len(records) == 3:
        third = [r for r in records if r["tags"] and r != marker[0]]
        require(
            len(third) == 1
            and len(third[0]["tags"]) == 1
            and re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", third[0]["tags"][0])
        )
    return records


def extract_evidence(blob, digest):
    require(len(blob) <= ZIP_MAX and digest == "sha256:" + sha(blob))
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        members = archive.infolist()
        require(len(members) == 1)
        member = members[0]
        mode = (member.external_attr >> 16) & 0o170000
        require(
            member.filename == "evidence.json"
            and not member.is_dir()
            and mode in (0, 0o100000)
            and not (member.flag_bits & 1)
            and 0 < member.file_size <= EVIDENCE_MAX
            and 0 < member.compress_size <= ZIP_MAX
        )
        with archive.open(member) as stream:
            raw = stream.read(EVIDENCE_MAX + 1)
        require(len(raw) == member.file_size)
    return raw


def verify_log(log, digest):
    # Only accept native log output lines, not echoed workflow commands or
    # workflow summaries; ensure exact single checksum marker, no extra text.
    pattern = re.compile(
        rb"(?m)^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z "
        rb"Hookstride private bridge observer evidence SHA256: ([a-f0-9]{64})\r?$"
    )
    require(pattern.findall(log) == [digest.encode("ascii")])


def validate_bridge_proof(proof, expected_manifest):
    require(
        isinstance(proof, dict)
        and set(proof)
        == {
            "kind",
            "manifest",
            "config",
            "base_config",
            "base_diff_ids",
            "bridge_diff_ids",
            "roundtrip",
            "protected_pre_post_runtime",
            "old_base_registry_access",
            "deployment_authorized",
        }
        and proof["kind"] == "bridge-only-private-registry-and-runtime-review-only"
        and proof["manifest"] == expected_manifest
        and proof["config"] == CONFIG
        and proof["base_config"] == BASE_CONFIG
        and proof["protected_pre_post_runtime"] is True
        and proof["old_base_registry_access"] is False
        and proof["deployment_authorized"] is False
    )
    base, bridge = proof["base_diff_ids"], proof["bridge_diff_ids"]
    require(
        isinstance(base, list)
        and isinstance(bridge, list)
        and len(base) == 7
        and len(bridge) == 9
        and bridge[:7] == base
        and all(isinstance(value, str) and DIGEST.fullmatch(value) for value in bridge)
        and sha(canonical(base) + b"\n") == BASE_DIFF_HASH
    )
    require(
        proof["roundtrip"]
        == {
            "kind": "legacy-bridge-registry-roundtrip-only",
            "deployment_authorized": False,
            "base": BASE_IMAGE,
            "bridge_manifest_digest": expected_manifest,
            "bridge_config_id": CONFIG,
            "recipe_revision": RECIPE_REVISION,
            "recipe_sha256": RECIPE_SHA256,
            "layer_count": 9,
        }
    )


def validate_evidence(
    raw,
    *,
    run,
    attempt,
    source,
    control,
    tools,
    mode,
    begin,
    end,
    expected_manifest=None,
    expected_tag=None,
):
    doc = parse(raw)
    require(canonical(doc) == raw)
    require(
        set(doc)
        == {
            "schema_version",
            "kind",
            "repository",
            "control_revision",
            "source_revision",
            "tools_revision",
            "workflow",
            "run_id",
            "run_attempt",
            "mode",
            "inventory",
            "anonymous_denied",
            "acl_reviewed",
            "observed_at",
            "bridge_proof",
            "deployment_authorized",
        }
    )
    require(
        type(doc["schema_version"]) is int
        and doc["schema_version"] == 1
        and doc["kind"] == "private-bridge-native-observation-v1"
        and doc["repository"] == REPO
        and doc["workflow"] == WORKFLOW
        and doc["control_revision"] == control
        and doc["source_revision"] == source
        and doc["tools_revision"] == tools
        and doc["mode"] == mode
        and type(doc["run_id"]) is int
        and doc["run_id"] == run
        and type(doc["run_attempt"]) is int
        and doc["run_attempt"] == attempt
        and doc["anonymous_denied"] is True
        and doc["acl_reviewed"] is False
        and doc["deployment_authorized"] is False
    )
    observed = utc(doc["observed_at"])
    require(begin <= observed <= end)
    records = validate_inventory(doc["inventory"])
    if expected_manifest is None:
        require(expected_tag is None and len(records) == 2 and mode == "metadata")
    else:
        require(
            DIGEST.fullmatch(expected_manifest)
            and re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", expected_tag)
            and len(records) == 3
            and sum(r["name"] == expected_manifest and r["tags"] == [expected_tag] for r in records)
            == 1
        )
    if mode == "metadata":
        require(doc["bridge_proof"] is None)
    else:
        validate_bridge_proof(doc["bridge_proof"], expected_manifest)
    return doc


def verify(
    github,
    *,
    run,
    attempt,
    job,
    artifact,
    source,
    control,
    tools,
    workflow_sha256,
    actor,
    mode,
    now,
    expected_manifest=None,
    expected_tag=None,
):
    require(
        all(posint(x) for x in (run, attempt, job, artifact))
        and all(SHA.fullmatch(x) for x in (source, control, tools))
        and HASH.fullmatch(workflow_sha256)
        and actor == "quarj0"
        and mode in ("metadata", "bridge-proof")
    )
    require((expected_manifest is None) == (expected_tag is None))
    if expected_manifest is not None:
        require(
            DIGEST.fullmatch(expected_manifest)
            and re.fullmatch(r"owner-bridge-[0-9]{10}-[0-9]{18,30}", expected_tag)
        )
    require((mode == "metadata") == (expected_manifest is None))
    started = time.monotonic()
    base = "/repos/" + REPO
    public = "/repos/" + SOURCE_REPO

    def repo_state():
        private = github.doc(base)
        public_repo = github.doc(public)
        require(
            private["full_name"] == REPO
            and private["private"] is True
            and private["fork"] is False
            and private["default_branch"] == "main"
            and public_repo["full_name"] == SOURCE_REPO
            and public_repo["private"] is False
            and public_repo["fork"] is False
            and public_repo["default_branch"] == "main"
        )
        require(github.doc(base + "/git/ref/heads/main")["object"]["sha"] == control)
        require(github.doc(public + "/git/ref/heads/main")["object"]["sha"] == source)
        return private["id"]

    require(github.doc("/user")["login"] == actor)
    repo_id = repo_state()
    require(posint(repo_id))
    require(github.doc(public + "/commits/" + tools)["sha"] == tools)
    reviewed = github.doc(base + "/contents/" + WORKFLOW + "?ref=" + control)
    require(
        reviewed["type"] == "file"
        and reviewed["path"] == WORKFLOW
        and reviewed["encoding"] == "base64"
    )
    yaml = base64.b64decode("".join(reviewed["content"].split()), validate=True)
    require(0 < len(yaml) <= EVIDENCE_MAX and sha(yaml) == workflow_sha256)

    workflow = github.doc(base + "/actions/workflows/private-bridge-observer.yml")
    require(
        workflow["path"] == WORKFLOW and workflow["state"] == "active" and posint(workflow["id"])
    )
    run_path = base + "/actions/runs/" + str(run)
    attempt_path = run_path + "/attempts/" + str(attempt)

    def run_state(doc):
        require(
            doc["id"] == run
            and doc["run_attempt"] == attempt
            and doc["workflow_id"] == workflow["id"]
            and doc["path"] in (WORKFLOW, WORKFLOW + "@main", WORKFLOW + "@refs/heads/main")
            and not doc.get("referenced_workflows")
            and doc["event"] == "workflow_dispatch"
            and doc["head_branch"] == "main"
            and doc["head_sha"] == control
            and doc["status"] == "completed"
            and doc["conclusion"] == "success"
            and doc["actor"]["login"] == actor
            and doc["triggering_actor"]["login"] == actor
            and doc["repository"]["id"] == repo_id
            and doc["repository"]["full_name"] == REPO
            and doc["head_repository"]["id"] == repo_id
            and doc["head_repository"]["full_name"] == REPO
        )
        return (utc(doc["run_started_at"]), utc(doc["updated_at"]))

    run_doc = github.doc(run_path)
    attempt_doc = github.doc(attempt_path)
    bounds = run_state(run_doc)
    require(run_state(attempt_doc) == bounds)
    begin, end = bounds
    require(begin <= end <= now and now - end <= timedelta(minutes=15))

    def checked_job():
        listed = github.doc(attempt_path + "/jobs?per_page=100")
        require(listed["total_count"] == 1 and len(listed["jobs"]) == 1)
        detail = github.doc(base + "/actions/jobs/" + str(job))
        fields = (
            "id",
            "run_id",
            "head_sha",
            "head_branch",
            "name",
            "status",
            "conclusion",
            "labels",
            "started_at",
            "completed_at",
        )
        require(all(listed["jobs"][0][field] == detail[field] for field in fields))
        require(
            detail["id"] == job
            and detail["run_id"] == run
            and detail.get("run_attempt", attempt) == attempt
            and listed["jobs"][0].get("run_attempt", attempt) == attempt
            and detail["head_sha"] == control
            and detail["head_branch"] == "main"
            and detail["name"] == JOB
            and detail["status"] == "completed"
            and detail["conclusion"] == "success"
            and detail["labels"] in (["ubuntu-latest"], ["ubuntu-24.04"])
        )
        # Native hosted label verified against reviewed workflow. A self-hosted
        # job cannot substitute itself via an extra label.
        require(begin <= utc(detail["started_at"]) <= utc(detail["completed_at"]) <= end)
        return detail

    job_doc = checked_job()
    expected_artifact = f"private-bridge-observer-{run}-{attempt}"

    def checked_artifact():
        listed = github.doc(run_path + "/artifacts?per_page=100")
        require(
            type(listed["total_count"]) is int
            and listed["total_count"] == len(listed["artifacts"])
            and 0 < len(listed["artifacts"]) <= 100
        )
        matches = [a for a in listed["artifacts"] if a["name"] == expected_artifact]
        require(len(matches) == 1 and matches[0]["id"] == artifact)
        detail = github.doc(base + "/actions/artifacts/" + str(artifact))
        for field in (
            "id",
            "name",
            "size_in_bytes",
            "expired",
            "digest",
            "created_at",
            "expires_at",
        ):
            require(detail[field] == matches[0][field])
        require(
            detail["id"] == artifact
            and detail["name"] == expected_artifact
            and detail["expired"] is False
            and posint(detail["size_in_bytes"])
            and detail["size_in_bytes"] <= ZIP_MAX
            and DIGEST.fullmatch(detail["digest"])
            and begin <= utc(detail["created_at"]) <= end
            and now < utc(detail["expires_at"])
        )
        association = detail["workflow_run"]
        require(
            association["id"] == run
            and association["repository_id"] == repo_id
            and association["head_repository_id"] == repo_id
            and association["head_branch"] == "main"
            and association["head_sha"] == control
        )
        return detail

    artifact_doc = checked_artifact()
    blob = github.read(base + "/actions/artifacts/" + str(artifact) + "/zip", ZIP_MAX)
    require(len(blob) == artifact_doc["size_in_bytes"])
    raw = extract_evidence(blob, artifact_doc["digest"])
    log = github.read(base + "/actions/jobs/" + str(job) + "/logs", LOG_MAX)
    verify_log(log, sha(raw))
    evidence = validate_evidence(
        raw,
        run=run,
        attempt=attempt,
        source=source,
        control=control,
        tools=tools,
        mode=mode,
        begin=utc(job_doc["started_at"]),
        end=utc(job_doc["completed_at"]),
        expected_manifest=expected_manifest,
        expected_tag=expected_tag,
    )
    # Fail closed on current ref, run attempt, job or artifact metadata drift.
    require(
        repo_state() == repo_id
        and github.doc("/user")["login"] == actor
        and github.doc(run_path) == run_doc
        and github.doc(attempt_path) == attempt_doc
        and checked_job() == job_doc
        and checked_artifact() == artifact_doc
    )
    verified_at = now + timedelta(seconds=time.monotonic() - started)
    require(verified_at - end <= timedelta(minutes=15))
    return {
        "kind": "authenticated-native-private-observer-verification-v1",
        "repository": REPO,
        "repository_id": repo_id,
        "workflow": WORKFLOW,
        "workflow_id": workflow["id"],
        "workflow_sha256": workflow_sha256,
        "run_id": run,
        "run_attempt": attempt,
        "job_id": job,
        "artifact_id": artifact,
        "artifact_sha256": artifact_doc["digest"],
        "job_log_sha256": sha(log),
        "evidence_sha256": sha(raw),
        "verified_evidence": evidence,
        "authenticated_reader": actor,
        "native_observer_identity": "github-actions:" + REPO,
        "verified_at": verified_at.isoformat(),
        "manual_acl_review_required": True,
        "independent_local_signature_required": True,
        "publication_authorized": False,
        "deployment_authorized": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "attempt", "job", "artifact"):
        parser.add_argument("--" + name, type=int, required=True)
    for name in ("source", "control", "tools", "workflow-sha256", "actor", "mode"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--expected-manifest")
    parser.add_argument("--expected-tag")
    args = vars(parser.parse_args())
    try:
        receipt = verify(GitHub(), **args, now=datetime.now(UTC))
        sys.stdout.buffer.write(canonical(receipt) + b"\n")
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        UnicodeError,
        RecursionError,
    ):
        print(
            "Native private observer verification refused; no signature or authority issued.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
