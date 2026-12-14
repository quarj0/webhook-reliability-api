"""Host-only, read-only check for old application stacks sharing the primary DB."""

import argparse
import hashlib
import json
import subprocess
from urllib.parse import unquote, urlsplit


def identity(values, project):
    raw = values.get("DATABASE_URL", "")
    if not raw:
        if values.get("HOOKSTRIDE_API_DEV") == "1":
            return "internal-development", (project, values.get("POSTGRES_DB", "webhooks"))
        raise ValueError("A database target could not be identified privately.")
    uri = urlsplit(raw)
    host = (uri.hostname or "").lower()
    if host.endswith(".neon.tech"):
        return "neon", (host.replace("-pooler.", "."), unquote(uri.path))
    if host.startswith("db.") and host.endswith(".supabase.co"):
        return "supabase", (host.split(".")[1], unquote(uri.path))
    if host.endswith(".pooler.supabase.com") and "." in (uri.username or ""):
        return "supabase", (unquote(uri.username).rsplit(".", 1)[1].lower(), unquote(uri.path))
    raise ValueError("Unrecognized provider alias; inspect its identity privately before cutover.")


def fingerprint(values, project):
    provider, target = identity(values, project)
    encoded = json.dumps([provider, *target]).encode()
    return provider, hashlib.sha256(encoded).digest()


def docker(*arguments):
    return subprocess.run(
        ["docker", *arguments], check=True, capture_output=True, text=True, timeout=30
    ).stdout


def inspect_projects(projects, selected):
    rows = []
    for project in projects:
        inventory = docker(
            "ps", "-q", "--filter", "label=com.docker.compose.project=" + project
        ).split()
        if not inventory:
            continue
        containers = json.loads(docker("inspect", *inventory))
        for container in containers:
            labels = container["Config"].get("Labels") or {}
            service = labels.get("com.docker.compose.service")
            if service not in {"api", "worker", "beat", "delivery-recovery", "migrate"}:
                continue
            values = dict(
                value.split("=", 1) for value in container["Config"].get("Env", []) if "=" in value
            )
            provider, target = fingerprint(values, project)
            rows.append(
                {
                    "project": project,
                    "service": service,
                    "container": container["Name"].lstrip("/"),
                    "provider": provider,
                    "target": target,
                }
            )
    current = [row for row in rows if row["project"] == selected]
    api = [row for row in current if row["service"] == "api"]
    if len(api) != 1 or not {"api", "worker", "beat"} <= {row["service"] for row in current}:
        raise ValueError("Expected the selected API, worker and beat before maintenance.")
    target = api[0]["target"]
    consistent = all(row["target"] == target for row in current)
    other = [
        row["container"] for row in rows if row["project"] != selected and row["target"] == target
    ]
    return {
        "source_provider": api[0]["provider"],
        "selected_services": len(current),
        "selected_stack_same_database": consistent,
        "outside_writer_containers": other,
        "safe_inventory": consistent and not other,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selected-project", required=True)
    parser.add_argument("--inspect-project", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        projects = list(dict.fromkeys([args.selected_project, *args.inspect_project]))
        result = inspect_projects(projects, args.selected_project)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["safe_inventory"] else 1
    except Exception as exc:
        # Docker/URI exceptions can include the inspected environment. Type only.
        print(json.dumps({"safe_inventory": False, "error_type": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
