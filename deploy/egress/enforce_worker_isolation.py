"""Host-side staging deployment hook; Docker access is never given to a worker.

Inspect by default. --repair only disconnects externally routed networks from
one explicitly selected Compose staging worker, then restarts it and runs the
existing egress smoke test. It never edits volumes or another service.
"""

import argparse
import json
import re
import subprocess


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, text=True, capture_output=True, timeout=90
    ).stdout


def validate_worker(container, project, networks):
    config = container["Config"]
    labels = config.get("Labels") or {}
    environment = dict(value.split("=", 1) for value in config.get("Env", []) if "=" in value)
    if (
        labels.get("com.docker.compose.project") != project
        or labels.get("com.docker.compose.service") != "worker"
        or environment.get("HOOKSTRIDE_API_DEV") != "1"
    ):
        raise ValueError("Refusing to modify a service outside the selected staging worker.")
    if len([network for network in networks if network.get("Internal")]) < 2:
        raise ValueError("Expected private database/broker and egress networks before repair.")
    return [network["Name"] for network in networks if not network.get("Internal")]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose-project", required=True)
    parser.add_argument("--repair", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", args.compose_project):
        parser.error("Invalid Compose project name.")
    ids = docker(
        "ps",
        "-aq",
        "--filter",
        "label=com.docker.compose.project=" + args.compose_project,
        "--filter",
        "label=com.docker.compose.service=worker",
    ).split()
    if len(ids) != 1:
        raise ValueError("Select a Compose project with exactly one staging worker.")
    container = json.loads(docker("inspect", ids[0]))[0]
    names = list(container["NetworkSettings"]["Networks"])
    networks = json.loads(docker("network", "inspect", *names))
    external = validate_worker(container, args.compose_project, networks)
    print(json.dumps({"worker": ids[0], "external_networks": external, "repair": args.repair}))
    if not args.repair:
        return 1 if external else 0
    if external:
        docker("stop", ids[0])
    for network in external:
        docker("network", "disconnect", "--force", network, ids[0])
    if external:
        docker("start", ids[0])
    # Re-read the actual topology before any acceptance traffic is sent.
    container = json.loads(docker("inspect", ids[0]))[0]
    networks = json.loads(docker("network", "inspect", *container["NetworkSettings"]["Networks"]))
    if validate_worker(container, args.compose_project, networks):
        raise ValueError("External worker network remains attached.")
    print(docker("exec", ids[0], "python", "deploy/egress/smoke_check.py"), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
