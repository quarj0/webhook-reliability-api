"""Classify a verified backend-dev push before any runtime deployment."""
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Changes to the classifier itself require runtime validation: a repaired
# deployment gate must revalidate the current tree, not skip its deployment.
TOOLING = frozenset({
    b".github/workflows/backend-dev-ci.yml",
    b".github/workflows/ci.yml",
    b"deploy/staging-pilot/redis-network.compose.yml",
    b"docs/STAGING_API_IMAGE_ROLLING_PILOT.md",
    b"docs/STAGING_API_PILOT_NETWORK.md",
    b"docs/STAGING_API_RELEASE.md",
    b"scripts/ci/deploy-coolify-staging.sh",
    b"scripts/staging_api_release.py",
    b"scripts/staging_coolify_readiness_evidence.py",
    b"scripts/staging_tcp_drain_evidence.py",
    b"scripts/staging_traefik_release.py",
    b"tests/test_classify_staging_deploy.py",
    b"tests/test_coolify_staging_pin.py",
    b"tests/test_staging_api_image_contract.py",
    b"tests/test_staging_api_release.py",
    b"tests/test_staging_coolify_readiness_evidence.py",
    b"tests/test_staging_pilot_network_contract.py",
    b"tests/test_staging_tcp_drain_evidence.py",
    b"tests/test_staging_traefik_release.py",
})
SHA = re.compile(r"[0-9a-f]{40}")
REF = "refs/heads/backend-dev"
REPOSITORY = "quarj0/webhook-reliability-api"
URL = f"https://github.com/{REPOSITORY}.git"
STAGING_WORKFLOW = b".github/workflows/backend-dev-ci.yml"
AUTO_DEPLOY_MARKER = b"      STAGING_DJANGO_AUTO_DEPLOY: 'true'"
GO_AUTO_DEPLOY_MARKER = b"      STAGING_GO_AUTO_DEPLOY: 'true'"
GO_RUNTIME_TRIGGER_MARKER = b"      - 'dataplane/**'"


def classify(diff):
    """Read git --name-status -z output; invalid/ambiguous diffs cannot deploy."""
    fields = diff.split(b"\0")
    if not diff or fields[-1] != b"" or len(fields) % 2 != 1:
        raise ValueError("Missing or malformed staging push diff.")
    paths = set()
    for status, path in zip(fields[:-1:2], fields[1:-1:2], strict=True):
        if status not in {b"A", b"D", b"M"} or not path or path in paths:
            raise ValueError("Unsupported status or ambiguous path in staging push diff.")
        paths.add(path)
    return "tooling" if paths <= TOOLING else "runtime"


def git(*args, env=None):
    return subprocess.run(
        ("git", *args), check=True, stdout=subprocess.PIPE, env=env, timeout=60,
    ).stdout


def classify_push(event, expected_sha, expected_ref):
    before, after = event.get("before"), event.get("after")
    if (event.get("ref") != REF or expected_ref != REF or event.get("forced") is not False
        or any(not isinstance(value, str) or not SHA.fullmatch(value) or value == "0" * 40
               for value in (before, after))
        or after != expected_sha or before == after):
        raise ValueError("Missing or inconsistent backend-dev push revisions.")
    if git("rev-parse", "HEAD").strip() != after.encode("ascii"):
        raise ValueError("Checked out revision does not match the verified push.")
    diff = verified_diff(before, after)
    kind = classify(diff)
    if kind == "tooling" and staging_policy_change(before, after, diff) == (False, True):
        # Enabling the deployment path must validate and deploy the current tree
        # even when the repair itself only touches tooling.
        return "runtime"
    return kind


def verified_diff(before, after):
    for rev in (before, after):
        if not SHA.fullmatch(rev) or rev == "0" * 40:
            raise ValueError("Invalid revision in staging range.")
        git("cat-file", "-e", rev + "^{commit}")
    git("merge-base", "--is-ancestor", before, after)
    # Compare both paths of a rename as deletion/addition. Git rename similarity
    # is heuristic; a runtime path must never disappear into a tooling rename.
    return git(
        "diff", "--name-status", "-z", "--no-renames", "--no-ext-diff", before, after, "--",
    )


def staging_policy_change(before, after, diff):
    """Detect deployment activation or Go trigger changes, not arbitrary CI edits."""
    if STAGING_WORKFLOW not in diff.split(b"\0")[1:-1:2]:
        return None
    path = STAGING_WORKFLOW.decode("ascii")
    old, new = (set(git("show", f"{rev}:{path}").splitlines()) for rev in (before, after))
    markers = {AUTO_DEPLOY_MARKER, GO_AUTO_DEPLOY_MARKER, GO_RUNTIME_TRIGGER_MARKER}
    if (new - old) & markers:
        return False, True
    if (old - new) & markers:
        return True, False
    return None


def deployment_candidate(candidate, latest):
    if not SHA.fullmatch(candidate) or not SHA.fullmatch(latest) or "0" * 40 in (candidate, latest):
        raise ValueError("Invalid staging deployment candidate or branch head.")
    if git("rev-parse", "HEAD").strip() != candidate.encode("ascii"):
        raise ValueError("Checked out revision does not match the deployment candidate.")
    if candidate == latest:
        return "current"
    diff = verified_diff(candidate, latest)
    if not diff:
        # Only candidate freshness may accept an empty diff: both reviewed
        # revisions are known, ancestry was proven, and the trees are identical.
        trees = git("rev-parse", candidate + "^{tree}", latest + "^{tree}").splitlines()
        if len(trees) == 2 and trees[0] == trees[1]:
            return "current"
        raise ValueError("Empty staging candidate diff disagrees with the commit trees.")
    if classify(diff) != "tooling" or staging_policy_change(candidate, latest, diff):
        return "superseded"
    return "current"


def fetch_latest(token):
    # Scope the existing read-only GitHub credential only to this fixed repo.
    # Use environment config so no credential is passed in argv or written to disk.
    if not token or "\r" in token or "\n" in token:
        raise ValueError("Missing staging GitHub fetch credential.")
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": f"http.{URL}.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {auth}",
        "GIT_CONFIG_KEY_1": "credential.helper",
        "GIT_CONFIG_VALUE_1": "",
    }
    git("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--", URL, REF, env=env)
    return git("rev-parse", "--verify", "FETCH_HEAD^{commit}").strip().decode("ascii")


def general_ci_result(payload, expected_sha):
    """Select the newest substantive exact-commit run, never hide a failure."""
    if not SHA.fullmatch(expected_sha) or not isinstance(payload, dict):
        raise ValueError("Invalid general CI evidence.")
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("Missing general CI runs.")
    for run in runs:
        if (
            not isinstance(run, dict)
            or run.get("head_sha") != expected_sha
            or run.get("head_branch") != "backend-dev"
            or run.get("event") != "push"
            or type(run.get("run_number")) is not int
            or type(run.get("run_attempt")) is not int
        ):
            raise ValueError("Unexpected general CI evidence.")
    for run in sorted(
        runs, key=lambda row: (row["run_number"], row["run_attempt"]), reverse=True,
    ):
        if run.get("status") != "completed":
            return "waiting"
        result = run.get("conclusion")
        if result == "cancelled":
            # A duplicate cancellation is not a test result. A real newer
            # failure or pending run remains a hard blocker.
            continue
        if result == "success":
            return "success"
        return "failure"
    return "waiting"


def main():
    try:
        env = os.environ
        if env["GITHUB_EVENT_NAME"] != "push":
            raise ValueError("Staging deployment classification requires a push.")
        if sys.argv[1:] == ["ci-result"]:
            if env["GITHUB_REF"] != REF or env["GITHUB_REPOSITORY"] != REPOSITORY:
                raise ValueError("Unexpected staging GitHub deployment scope.")
            print(general_ci_result(json.load(sys.stdin), env["GITHUB_SHA"]))
            return
        if sys.argv[1:] == ["approve-candidate"]:
            if env["GITHUB_REF"] != REF or env["GITHUB_REPOSITORY"] != REPOSITORY:
                raise ValueError("Unexpected staging GitHub deployment scope.")
            print(deployment_candidate(env["GITHUB_SHA"], fetch_latest(env["GH_TOKEN"])))
            return
        if sys.argv[1:]:
            raise ValueError("Unknown staging classifier action.")
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
        result = classify_push(event, env["GITHUB_SHA"], env["GITHUB_REF"])
        with Path(env["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"kind={result}\n")
        print(f"Staging push classified as {result}.")
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit("Unable to establish a safe staging deployment classification.") from exc


if __name__ == "__main__":
    main()
