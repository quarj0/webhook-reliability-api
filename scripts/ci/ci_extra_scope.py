"""Select independent package/data-plane checks from the existing conservative diff."""

import json
import os
import subprocess
from pathlib import Path

from change_scope import changed_files

CONFIG = Path(__file__).with_name("ci_policy.json")


def select(changes, ref, event, config):
    packages = config["packages"]
    if event != "push" or not ref.startswith("refs/heads/") or not changes:
        return set(packages)
    if any(status not in {"A", "M", "D"} for status, _ in changes):
        return set(packages)
    paths = {p for _, p in changes}
    # CI routing changes must exercise every registered package workflow.
    if any(
        p == ".github/workflows/ci.yml"
        or p
        in {
            "scripts/ci/change_scope.py",
            "scripts/ci/ci_extra_scope.py",
            "scripts/ci/ci_policy.json",
            "scripts/ci/check_ci_policy.py",
            "scripts/ci/test_ci_policy.py",
            "scripts/ci/test_change_scope.py",
        }
        for p in paths
    ):
        return set(packages)
    selected = {
        key
        for key, (prefix, workflow) in packages.items()
        if any(p.startswith(prefix) or p == ".github/workflows/" + workflow for p in paths)
    }
    # Shared SDK packaging and source tooling can affect all language packages.
    if any(
        (
            p.startswith("sdk/")
            and not any(
                p.startswith(prefix)
                for key, (prefix, _) in packages.items()
                if key.startswith("sdk_")
            )
        )
        or p in {
            "scripts/ci/sdk-native-container.sh",
            "scripts/ci/sdk-native-contracts.sh",
            "scripts/ci/rootless-docker.sh",
        }
        for p in paths
    ):
        selected.update(key for key in packages if key.startswith("sdk_"))
    if "go_data_plane" in packages and (
        ref in config["go_full_refs"]
        or any(
            (p.startswith("apps/")
             and not p.startswith(("apps/support/", "apps/operator_dashboard/")))
            or p.startswith(("config/", "docker-compose.go-"))
            or p in {"scripts/ci/rootless-docker.sh", "scripts/ci/go-reliability-fixture.sh"}
            for p in paths
        )
    ):
        selected.add("go_data_plane")
    return selected


def main():
    config = json.loads(CONFIG.read_text())
    try:
        changes = changed_files()
        selected = select(
            changes,
            os.environ.get("GITHUB_REF", ""),
            os.environ.get("GITHUB_EVENT_NAME", ""),
            config,
        )
    except (OSError, ValueError, subprocess.CalledProcessError):
        selected = set(config["packages"])
    output = "".join(
        f"{key}_required={str(key in selected).lower()}\n" for key in config["packages"]
    )
    print(output, end="")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            stream.write(output)


if __name__ == "__main__":
    main()
