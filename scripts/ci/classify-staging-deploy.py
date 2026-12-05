"""Classify a verified backend-dev push before any runtime deployment."""
import json
import os
import re
import subprocess
from pathlib import Path

TOOLING = frozenset({
    b".github/workflows/backend-dev-ci.yml",
    b"docs/STAGING_API_RELEASE.md",
    b"scripts/ci/classify-staging-deploy.py",
    b"scripts/staging_api_release.py",
    b"scripts/staging_tcp_drain_evidence.py",
    b"scripts/staging_traefik_release.py",
    b"tests/test_classify_staging_deploy.py",
    b"tests/test_staging_api_release.py",
    b"tests/test_staging_tcp_drain_evidence.py",
    b"tests/test_staging_traefik_release.py",
})
SHA = re.compile(r"[0-9a-f]{40}")
REF = "refs/heads/backend-dev"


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


def git(*args):
    return subprocess.run(("git", *args), check=True, stdout=subprocess.PIPE).stdout


def classify_push(event, expected_sha, expected_ref):
    before, after = event.get("before"), event.get("after")
    if (event.get("ref") != REF or expected_ref != REF or event.get("forced") is not False
        or any(not isinstance(value, str) or not SHA.fullmatch(value) or value == "0" * 40
               for value in (before, after))
        or after != expected_sha or before == after):
        raise ValueError("Missing or inconsistent backend-dev push revisions.")
    if git("rev-parse", "HEAD").strip() != after.encode("ascii"):
        raise ValueError("Checked out revision does not match the verified push.")
    for rev in (before, after):
        git("cat-file", "-e", rev + "^{commit}")
    git("merge-base", "--is-ancestor", before, after)
    return classify(git("diff", "--name-status", "-z", "--find-renames", "--no-ext-diff",
                        before, after, "--"))


def main():
    try:
        env = os.environ
        if env["GITHUB_EVENT_NAME"] != "push":
            raise ValueError("Staging deployment classification requires a push.")
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
        result = classify_push(event, env["GITHUB_SHA"], env["GITHUB_REF"])
        with Path(env["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"kind={result}\n")
        print(f"Staging push classified as {result}.")
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit("Unable to establish a safe staging deployment classification.") from exc


if __name__ == "__main__":
    main()
