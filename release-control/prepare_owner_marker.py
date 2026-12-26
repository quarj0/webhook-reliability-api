"""Emit an owner-local scratch marker/check script, never an app publication."""

import argparse
import hashlib
import re
import shlex
import sys
from pathlib import Path

import yaml


def generate(raw, source, control, action, marker):
    expected = "3e2ec21a386e3c3d3654113cedf340840363ffa835a5362d2187a5e26f720172"
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Review template before use")
    if not all(re.fullmatch(r"[a-f0-9]{40}", item) for item in (source, control)):
        raise ValueError("Require exact reviewed revisions")
    init = "initialize-release2-legacy-bridge-package-only"
    inspect = "inspect-bridge-package-only"
    if action not in (init, inspect):
        raise ValueError("No runtime publication action")
    if (action == init and marker) or (
        action == inspect and not re.fullmatch(r"initialize-[0-9]+-[0-9]+", marker)
    ):
        raise ValueError("Invalid marker")
    data = yaml.safe_load(raw)
    preflight, step = (x["run"] for x in data["jobs"]["package"]["steps"])
    preflight = preflight.replace('test "$CONTROL_SHA" = "$GITHUB_SHA"', "true")
    step = step.replace(
        'printf \'%s\' "$GH_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR"',
        "gh auth token | docker login ghcr.io --username quarj0",
    )
    step = step.replace(
        'MARKER_TAG="initialize-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"',
        'MARKER_TAG="initialize-$(date +%s)-'
        "$(python3 -c 'import secrets; print(secrets.randbelow(10**12))')\"",
    )
    if "GITHUB_" in preflight + step or "GH_TOKEN" in preflight + step:
        raise ValueError("Hosted identity or credentials remain")
    return f"""#!/usr/bin/env bash
set -Eeuo pipefail
set +x
test "${{1:-}}" = {shlex.quote(action)}
test "${{2:-}}" = owner-reviewed-private-granular-access
test -z "${{DOCKER_HOST:-}}"
test "$(docker context show)" = default
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
env -i PATH="$PATH" HOME="$HOME" DOCKER_CONFIG="$tmp/registry" bash -s <<'LOCAL'
set -Eeuo pipefail
set +x
test "$(gh api user --jq .login)" = quarj0
export CONTROL_SHA={shlex.quote(control)}
export SOURCE_SHA={shlex.quote(source)}
export ACTION={shlex.quote(action)}
export MARKER_TAG={shlex.quote(marker)}
{preflight}
{step}
LOCAL
"""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("template", type=Path)
    p.add_argument("--source", required=True)
    p.add_argument("--control", required=True)
    p.add_argument("--action", required=True)
    p.add_argument("--marker", default="")
    a = p.parse_args()
    sys.stdout.write(generate(a.template.read_bytes(), a.source, a.control, a.action, a.marker))


if __name__ == "__main__":
    main()
