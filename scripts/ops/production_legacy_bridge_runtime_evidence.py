"""Bind independently authenticated bridge and desired runtime evidence.

Read-only rehearsal input. Not a private R2 admission receipt, operator
authorization, schema executor, or ordinary rollout candidate.
"""

import hashlib
import json

from production_candidate_admission import REPOSITORY, _matches
from production_legacy_bridge_publication_reader import retrieve_publication
from production_legacy_receipt_audit import audit
from verify_production_candidate import verified_runtime_candidate


def verify_bundle(
    client, bucket, *, publication_revision, publication_workflow_id,
    publication_run, publication_attempt, desired_runtime,
):
    # The complete desired runtime pin must come from independent review,
    # not from the bridge publication artifact or the latest mutable tag.
    if not isinstance(desired_runtime, dict) or set(desired_runtime) != {
        "revision", "run_id", "run_attempt", "image", "images",
    }:
        raise ValueError("An exact independently reviewed runtime pin is required.")
    expected = json.loads(json.dumps(desired_runtime))
    ref = client.metadata("/git/ref/heads/main")
    if not _matches(ref, ref="refs/heads/main") or not _matches(
        ref.get("object"), type="commit", sha=expected["revision"],
    ):
        raise ValueError("Desired runtime is not current main.")
    historical = audit(client, bucket)
    bridge = retrieve_publication(
        client, reviewed_revision=publication_revision,
        workflow_id=publication_workflow_id, run_id=publication_run,
        attempt=publication_attempt,
    )
    runtime = verified_runtime_candidate(client, expected["run_id"], bucket)
    if not _matches(runtime, **expected) or set(runtime) != set(expected):
        raise ValueError("Current verified runtime differs from reviewed pin.")
    if client.metadata("/git/ref/heads/main") != ref:
        raise ValueError("Main changed while binding evidence.")
    result = {
        "schema_version": 1,
        "kind": "legacy-bridge-runtime-rehearsal-evidence-only",
        "repository": REPOSITORY,
        "deployment_authorized": False,
        "historical": historical,
        "bridge": bridge,
        "desired_runtime": runtime,
    }
    raw = (json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n").encode()
    return {"evidence": result, "evidence_sha256": hashlib.sha256(raw).hexdigest()}
