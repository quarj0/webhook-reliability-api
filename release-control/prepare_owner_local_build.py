"""Generate a pinned, non-publishing local rehearsal; never a hosted receipt."""

import argparse
import hashlib
import re
import shlex
import sys
from pathlib import Path

import yaml

WORKFLOW_SHA = "d9cc94696a189048fb0d788b1f1a2c658eca26cda688eaa3079842c869e90971"
MAIN = "78ba77c7623fb81450b712bd817474b2a7e7926b"
STEPS = (
    "Pull only the exact verified legacy base",
    "Build locally and verify the exact overlay without publishing",
)


def require(condition):
    if not condition:
        raise ValueError("Reviewed workflow or local-only boundary did not match")


def generate(raw, reviewed_revision):
    require(hashlib.sha256(raw).hexdigest() == WORKFLOW_SHA)
    require(re.fullmatch(r"[0-9a-f]{40}", reviewed_revision))
    publish = yaml.safe_load(raw)["jobs"]["publish"]
    selected = [step["run"] for step in publish["steps"] if step.get("name") in STEPS]
    require(len(selected) == 2)
    pull, build = selected
    require(pull.count("printf '%s' \"$PACKAGE_TOKEN\"") == 1)
    pull = pull.replace(
        "printf '%s' \"$PACKAGE_TOKEN\" | docker login ghcr.io "
        '--username "$GITHUB_ACTOR" --password-stdin >/dev/null\nunset PACKAGE_TOKEN',
        "gh auth token | docker login ghcr.io --username quarj0 --password-stdin >/dev/null",
    )
    require("PACKAGE_TOKEN" not in pull and "GITHUB_ACTOR" not in pull)
    build = build.replace(
        '"hosted_run": os.environ["GITHUB_RUN_ID"],\n'
        '    "hosted_attempt": os.environ["GITHUB_RUN_ATTEMPT"],',
        '"execution": "owner-local",\n    "deployment_authorized": False,',
    )
    require("GITHUB_RUN_ID" not in build and "GITHUB_RUN_ATTEMPT" not in build)
    require(build.count('helper="$PWD/scripts/ci/legacy_bridge"') == 1)
    build = build.replace(
        'helper="$PWD/scripts/ci/legacy_bridge"', 'helper="$RECIPE_HELPER/scripts/ci/legacy_bridge"'
    )
    build = build.replace('"$GITHUB_OUTPUT"', '"$LOCAL_RESULT"')
    require("GITHUB_OUTPUT" not in build)
    require(not any(word in pull + build for word in ("docker push", "aws s3", "rclone")))
    exports = "\n".join(
        f"export {key}={shlex.quote(str(value))}" for key, value in publish["env"].items()
    )
    return f"""#!/usr/bin/env bash
set -Eeuo pipefail
set +x
# Use a dedicated disposable workstation builder, never a production daemon.
test "${{1:-}}" = verify-local-build-only
source_ref=repos/quarj0/webhook-reliability-api/git/ref/heads/main
test "$(gh api "$source_ref" --jq .object.sha)" = {reviewed_revision}
test -z "${{DOCKER_HOST:-}}"
test "$(docker context show)" = default
# Owner explicitly authorizes the existing historical READ-only audit.
test "${{2:-}}" = authorize-historical-read-audit-only
workdir=$(mktemp -d)
trap 'rm -rf -- "$workdir"' EXIT
mkdir "$workdir/audit" "$workdir/helper"
gitclean() {{
  env -i PATH="$PATH" HOME="$HOME" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
  git -c credential.helper= -c core.hooksPath=/dev/null "$@"
}}
gitclean clone --no-checkout --filter=blob:none \
https://github.com/quarj0/webhook-reliability-api.git "$workdir/recipe"
gitclean -C "$workdir/recipe" checkout --detach 7664b0fde995856835c5ee3c2163a901cccc5b3d
gitclean -C "$workdir/recipe" diff --exit-code HEAD
gitclean -C "$workdir/recipe" archive {MAIN} scripts/ops | tar -x -C "$workdir/audit"
gitclean -C "$workdir/recipe" archive 7664b0fde995856835c5ee3c2163a901cccc5b3d \
scripts/ci/legacy_bridge | tar -x -C "$workdir/helper"
audit="$workdir/audit/scripts/ops/production_legacy_receipt_audit.py"
python3 -B -E -s "$audit" >"$workdir/audit.json"
python3 -B - "$workdir/audit.json" <<'AUDIT'
import json, sys
expected = dict(kind="historical-receipt-audit-only", deployment_authorized=False,
    revision="4552257e5bde3a27531fddf874589ad0f4b36532", run_id=49189382812,
    run_attempt=1, job_id=151323146947,
    image="ghcr.io/quarj0/hookstride-production-django@sha256:8bc1e01ef3e4df9b21e724f20020567ad8e9c51c19c38dd8ee2af7f225e6a30d",
    receipt_sha256="8ae4c5f1f382a887689892888721d96af7b8c301dd3cd905badbe0c19b4c5812")
if json.load(open(sys.argv[1])) != expected:
    raise SystemExit("Historical evidence did not match")
AUDIT
# No R2 credentials or inherited token environment reach the Docker build.
cd "$workdir/recipe"
export DOCKER_CONFIG="$workdir/registry" LOCAL_RESULT="$workdir/build-id"
export RECIPE_HELPER="$workdir/helper"
env -i PATH="$PATH" HOME="$HOME" DOCKER_CONFIG="$DOCKER_CONFIG" LOCAL_RESULT="$LOCAL_RESULT" \
RECIPE_HELPER="$RECIPE_HELPER" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null bash -s <<'LOCAL'
set -Eeuo pipefail
set +x
test "$(gh api user --jq .login)" = quarj0
export PYTHONNOUSERSITE=1
{exports}
(
{pull}
)
(
{build}
)
LOCAL
source_ref=repos/quarj0/webhook-reliability-api/git/ref/heads/main
test "$(gh api "$source_ref" --jq .object.sha)" = {reviewed_revision}
echo "Local build only; not a hosted publication or admission receipt."
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("reviewed_workflow", type=Path)
    parser.add_argument("--reviewed-source-revision", required=True)
    args = parser.parse_args()
    sys.stdout.write(generate(args.reviewed_workflow.read_bytes(), args.reviewed_source_revision))


if __name__ == "__main__":
    main()
