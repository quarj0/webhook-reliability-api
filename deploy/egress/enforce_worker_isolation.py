"""Host-side isolated deployment hook; Docker access is never given to a worker.

Inspect by default. --repair only disconnects externally routed networks from
one explicitly selected Compose worker. Production requires its new private DB
gateway profile and verified upstream before disconnecting anything. It never
edits volumes or another service.
"""

import argparse
import json
import re
import subprocess


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, text=True, capture_output=True, timeout=90
    ).stdout


def environment(container):
    return dict(value.split("=", 1) for value in container["Config"].get("Env", []) if "=" in value)


def validate_worker(container, project, networks, *, production=False):
    config = container["Config"]
    labels = config.get("Labels") or {}
    values = environment(container)
    if (
        labels.get("com.docker.compose.project") != project
        or labels.get("com.docker.compose.service") != "worker"
    ):
        raise ValueError("Refusing to modify a service outside the selected worker.")
    if production:
        expected = {
            "HOOKSTRIDE_WORKER_ISOLATION": "production",
            "POSTGRES_CONNECT_HOSTADDR": "10.240.242.4",
            "POSTGRES_CONNECT_PORT": "5432",
            "WEBHOOK_EGRESS_PROXY": "http://10.240.242.3:3128",
        }
        if values.get("HOOKSTRIDE_API_DEV") == "1" or any(
            values.get(key) != value for key, value in expected.items()
        ):
            raise ValueError("Production repair requires the private database-gateway profile.")
    elif values.get("HOOKSTRIDE_API_DEV") != "1":
        raise ValueError("Refusing to modify a non-staging worker without an explicit profile.")
    if len([network for network in networks if network.get("Internal")]) < 2:
        raise ValueError("Expected private database/broker and egress networks before repair.")
    return [network["Name"] for network in networks if not network.get("Internal")]


def validate_gateway(worker, gateway, project):
    labels = gateway["Config"].get("Labels") or {}
    if (
        labels.get("com.docker.compose.project") != project
        or labels.get("com.docker.compose.service") != "database-gateway"
        or gateway.get("State", {}).get("Health", {}).get("Status") != "healthy"
        or not environment(worker).get("DATABASE_URL")
        or environment(worker).get("DATABASE_URL") != environment(gateway).get("DATABASE_URL")
    ):
        raise ValueError("A healthy gateway for the same configured database is required.")
    worker_networks = worker["NetworkSettings"]["Networks"]
    gateway_networks = gateway["NetworkSettings"]["Networks"]
    if not any(
        (net.get("IPAddress") or (net.get("IPAMConfig") or {}).get("IPv4Address")) == "10.240.242.2"
        and gateway_networks.get(name, {}).get("IPAddress") == "10.240.242.4"
        for name, net in worker_networks.items()
    ):
        raise ValueError("Worker and database gateway must share their private egress network.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose-project", required=True)
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--production", action="store_true")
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
        raise ValueError("Select a Compose project with exactly one worker.")
    container = json.loads(docker("inspect", ids[0]))[0]
    names = list(container["NetworkSettings"]["Networks"])
    networks = json.loads(docker("network", "inspect", *names))
    external = validate_worker(
        container, args.compose_project, networks, production=args.production
    )
    print(json.dumps({"worker": ids[0], "external_networks": external, "repair": args.repair}))
    if not args.repair:
        return 1 if external else 0
    if args.production:
        gateways = docker(
            "ps",
            "-q",
            "--filter",
            "label=com.docker.compose.project=" + args.compose_project,
            "--filter",
            "label=com.docker.compose.service=database-gateway",
        ).split()
        if len(gateways) != 1:
            raise ValueError("Expected exactly one running production database gateway.")
        gateway = json.loads(docker("inspect", gateways[0]))[0]
        validate_gateway(container, gateway, args.compose_project)
        print(
            docker("exec", gateways[0], "python", "deploy/egress/database_gateway.py", "--check"),
            end="",
        )
    if external:
        docker("stop", ids[0])
    for network in external:
        docker("network", "disconnect", "--force", network, ids[0])
    if external:
        docker("start", ids[0])
    # Re-read the actual topology before any acceptance traffic is sent.
    container = json.loads(docker("inspect", ids[0]))[0]
    networks = json.loads(docker("network", "inspect", *container["NetworkSettings"]["Networks"]))
    if validate_worker(container, args.compose_project, networks, production=args.production):
        raise ValueError("External worker network remains attached.")
    if args.production:
        print(
            docker("exec", ids[0], "python", "deploy/egress/database_gateway.py", "--check-worker"),
            end="",
        )
    smoke_args = ["--production"] if args.production else []
    print(docker("exec", ids[0], "python", "deploy/egress/smoke_check.py", *smoke_args), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
