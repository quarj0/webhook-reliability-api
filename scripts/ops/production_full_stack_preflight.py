"""Read-only preflight for the managed Django production stack.

Install only beside the independently trusted host controller after review.
No Docker create, stop, start, network mutation, migration or route switch.
The returned plan is evidence, not a full-stack deployment authorization.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from urllib.parse import parse_qsl, unquote, urlsplit
from uuid import UUID

from production_candidate_admission import IMAGE
from production_deploy_private import GO_ORIGINS, PUBLIC_GO_ORIGINS, generation_environment

PROJECT = "d4nqvxmg57abggqkd2ijljnx"
CA = "/run/hookstride-db/ca.crt"
BROKER_KEYS = ("DATABASE_URL", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND", "CACHE_URL")
REDIS_ALIAS = "hookstride-production-redis"
ROLES = ("worker", "beat", "delivery-recovery", "database-gateway")
COMMANDS = {
    "worker": [
        "python", "deploy/egress/start_worker.py", "celery", "-A", "config", "worker",
        "-P", "gevent", "-c", "100", "--prefetch-multiplier", "1", "-l", "info",
    ],
    "beat": [
        "celery", "-A", "config", "beat", "-l", "info", "--schedule",
        "/tmp/webhook-celerybeat-schedule",
    ],
    "delivery-recovery": ["python", "manage.py", "run_delivery_recovery"],
    "database-gateway": ["python", "deploy/egress/database_gateway.py"],
}
SHA = re.compile(r"[0-9a-f]{40}")
ID = re.compile(r"[0-9a-f]{64}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
DOCKER = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def docker(*args, timeout=30):
    result = subprocess.run(
        [*DOCKER, *args], check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=timeout, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"},
    )
    require(result.returncode == 0, "Read-only Docker inspection failed")
    return result.stdout


def inspect(kind, target):
    items = json.loads(docker("inspect", "--type", kind, target))
    require(isinstance(items, list) and len(items) == 1, "Ambiguous Docker inspection")
    return items[0]


def environment(container):
    env = {}
    for entry in container["Config"]["Env"]:
        key, sep, value = entry.partition("=")
        require(
            sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) and key not in env
            and not any(ch in value for ch in ("\n", "\r", "\x00")),
            "Invalid environment profile",
        )
        env[key] = value
    return env


def ca_mount(container):
    mounts = container["Mounts"]
    require(len(mounts) == 1, "Unexpected service mounts")
    mount = mounts[0]
    require(
        mount["Type"] == "bind" and mount["Destination"] == CA and mount["RW"] is False,
        "Expected read-only database CA",
    )
    return mount["Source"]


def profile(container):
    cfg, hc = container["Config"], container["HostConfig"]
    require(
        ID.fullmatch(container["Id"]) and IMAGE_ID.fullmatch(container["Image"])
        and container["State"]["Running"] is True
        and container["State"].get("Restarting") is False
        and hc["Privileged"] is False and hc.get("PortBindings") in (None, {})
        and hc.get("NetworkMode") not in ("host", "none")
        and not (hc.get("PidMode") or hc.get("IpcMode") == "host")
        and cfg.get("WorkingDir") == "/app"
        and cfg.get("Entrypoint") in (None, []) and cfg.get("User") not in ("", "0", "root", None),
        "Unexpected running service security profile",
    )
    return environment(container), ca_mount(container)


def runtime_background_bridge(role, container, private_network, revision, network_info):
    """Return the only extra network allowed for commissioned private Go access."""
    values = environment(container)
    attached = container["NetworkSettings"]["Networks"]
    if role == "database-gateway":
        require(private_network not in attached, "Django gateway must not join Go ingress")
        return set()
    require(container["Config"]["Labels"].get("org.opencontainers.image.revision") == revision,
            "Django background generation differs from serving API")
    generation_environment(values, revision, revision, background=True)
    needs_private = any(values.get(key) for key in GO_ORIGINS)
    require((private_network in attached) == needs_private,
            "Background Go origin and commissioned bridge do not match")
    if needs_private:
        require(network_info["Name"] == private_network and network_info["Driver"] == "bridge"
                and network_info["Internal"] is True and network_info["EnableIPv6"] is False,
                "Background Go access requires the isolated IPv4 ingress bridge")
    return {private_network} if needs_private else set()


def service_profile(role, container, api_env, api_ca, networks, *,
                    private_network=None, old_revision=None, new_revision=None):
    cfg = container["Config"]
    labels = cfg["Labels"]
    require(
        labels.get("com.docker.compose.project") == PROJECT
        and labels.get("com.docker.compose.service") == role
        and cfg["Cmd"] == COMMANDS[role],
        "Unexpected Compose service identity or command",
    )
    env, ca = profile(container)
    require(ca == api_ca, "Database CA differs from verified API")
    keys = ("DATABASE_URL",) if role == "database-gateway" else BROKER_KEYS
    require(all(api_env.get(key) and env.get(key) == api_env[key] for key in keys),
            "Database or broker configuration differs from verified API")
    attached = container["NetworkSettings"]["Networks"]
    require(set(attached) <= set(networks) and bool(attached), "Unknown service network")
    egress = PROJECT + "_egress"
    backend = PROJECT + "_backend"
    extra = set()
    if private_network is not None:
        extra = runtime_background_bridge(
            role, container, private_network, old_revision, networks[private_network],
        )
        if role != "database-gateway":
            updated = generation_environment(env, old_revision, new_revision, background=True)
            require(all(not updated.get(key) or updated[key] == api_env.get(key)
                        for key in (*GO_ORIGINS, *PUBLIC_GO_ORIGINS)),
                    "Background Go origins differ from verified candidate API")
    if role == "worker":
        require(
            set(attached) == {egress, backend} | extra
            and all(networks[name]["Internal"] is True for name in attached)
            and attached[egress]["IPAddress"] == "10.240.242.2"
            and env.get("HOOKSTRIDE_WORKER_ISOLATION") == "production"
            and env.get("POSTGRES_CONNECT_HOSTADDR") == "10.240.242.4"
            and env.get("POSTGRES_CONNECT_PORT") == "5432"
            and env.get("WEBHOOK_EGRESS_PROXY") == "http://10.240.242.3:3128",
            "Worker isolation or fixed gateway addresses differ",
        )
    elif role == "database-gateway":
        require(
            egress in attached and networks[egress]["Internal"] is True
            and attached[egress]["IPAddress"] == "10.240.242.4"
            and env.get("DATABASE_GATEWAY_BIND_HOST") == "10.240.242.4"
            and container["State"].get("Health", {}).get("Status") == "healthy",
            "Database gateway not healthy at the reviewed address",
        )
    else:
        require(egress not in attached, "Unexpected scheduler/recovery egress attachment")
    return {
        "id": container["Id"], "image_id": container["Image"],
        "networks": sorted(attached),
        "restart_policy": container["HostConfig"]["RestartPolicy"]["Name"],
    }



PUBLISHER_ROLE = "hookstride_prod_go_publisher"
PUBLISHER_DSN = "HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL"
PUBLISHER_PASSWORD = "HOOKSTRIDE_GO_PUBLISHER_DATABASE_PASSWORD"
FLEET_ROLE = "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN"
FLEET_PIN = "HOOKSTRIDE_GO_FLEET_TARGET_ID"


def _postgres_uri(value):
    """Parse only a single explicit PostgreSQL URI, without exposing secrets."""
    try:
        uri = urlsplit(value)
        parameters = parse_qsl(uri.query, keep_blank_values=True, strict_parsing=True)
        require(
            uri.scheme in ("postgresql", "postgres") and uri.hostname
            and "," not in uri.hostname and uri.username and uri.path.startswith("/")
            and bool(uri.path[1:]) and "/" not in unquote(uri.path[1:])
            and not uri.fragment and len({key for key, _ in parameters}) == len(parameters),
            "Invalid production database URI",
        )
        return (
            unquote(uri.username), uri.hostname, uri.port or 5432,
            unquote(uri.path[1:]), dict(parameters), bool(uri.password),
        )
    except (ValueError, TypeError):
        raise ValueError("Invalid production database URI") from None


def publisher_profile(api_env, services, *, require_production=False):
    """Validate the production refresh credential and scheduler binding pre-cutover.

    A legacy deployment has no publisher credential. Once the existing
    production fleet worker marker is configured, both beat and worker must
    agree on the pin. The private publisher secret belongs only to the
    isolated worker, not the public API, beat, gateway or recovery service.
    Actual TLS identity/SQL proofs are checked by the recurring command.
    """
    profiles = {role: environment(service) for role, service in services.items()}
    worker, beat = profiles["worker"], profiles["beat"]
    require(
        not any(env.get(key) for env in (
            api_env, beat, profiles["delivery-recovery"], profiles["database-gateway"],
        ) for key in (PUBLISHER_DSN, PUBLISHER_PASSWORD)),
        "Publisher credentials must be isolated to the production worker",
    )
    enabled = [
        env.get(FLEET_ROLE) == "hookstride_prod_go_worker" for env in (worker, beat)
    ]
    if not any(enabled):
        require(not require_production, "Runtime rollout requires the production publisher binding")
        require(
            not worker.get(PUBLISHER_DSN) and not worker.get(PUBLISHER_PASSWORD),
            "Publisher credential configured without the production scheduler binding",
        )
        return
    require(all(enabled), "Production publisher worker and beat roles differ")
    try:
        pin = UUID(worker.get(FLEET_PIN, ""))
        beat_pin = UUID(beat.get(FLEET_PIN, ""))
    except (ValueError, TypeError):
        raise ValueError("Invalid production publisher target pin") from None
    require(pin.int and pin == beat_pin, "Production publisher worker and beat pins differ")
    require(
        worker.get("HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN") == PUBLISHER_ROLE
        and worker.get("HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN") == "hookstride_prod_go_legacy"
        and worker.get("HOOKSTRIDE_WORKER_ISOLATION") == "production"
        and worker.get("POSTGRES_CONNECT_HOSTADDR") == "10.240.242.4"
        and worker.get("POSTGRES_CONNECT_PORT") == "5432",
        "Production publisher role or isolated gateway configuration differs",
    )
    user, host, port, db, query, has_password = _postgres_uri(worker.get(PUBLISHER_DSN, ""))
    source_user, source_host, source_port, source_db, source_query, _ = _postgres_uri(
        worker["DATABASE_URL"],
    )
    require(
        user == PUBLISHER_ROLE and source_user != user
        and (host, port, db) == (source_host, source_port, source_db)
        and port == 5432
        and not ({"host", "hostaddr", "port", "dbname", "user", "service"} & source_query.keys())
        and query.get("sslmode") == "verify-full" and query.get("sslrootcert") == CA
        and set(query) <= {"sslmode", "sslrootcert", "connect_timeout", "application_name"}
        and bool(has_password or worker.get(PUBLISHER_PASSWORD)),
        "Production publisher requires its restricted same-database TLS URI",
    )

def build_plan(candidate, api, image, services, networks, *,
               private_network=None, old_revision=None):
    require(
        SHA.fullmatch(candidate["revision"]) and re.fullmatch(IMAGE, candidate["image"])
        and type(candidate["run_id"]) is int and candidate["run_id"] > 0
        and type(candidate["run_attempt"]) is int and candidate["run_attempt"] > 0,
        "Invalid verified candidate identity",
    )
    api_env, api_ca = profile(api)
    require(
        api["Image"] == image["Id"] and candidate["image"] in image["RepoDigests"]
        and image["Config"]["Labels"]["org.opencontainers.image.revision"] == candidate["revision"]
        and api["Config"]["Labels"]["org.opencontainers.image.revision"] == candidate["revision"]
        and api["Config"]["Labels"]["traefik.enable"] == "false"
        and api["Name"] == "/hookstride-prod-private-candidate-" + candidate["revision"][:7],
        "Private API does not match immutable candidate",
    )
    require(
        all(api_env.get(key) for key in BROKER_KEYS)
        and all(api_env[key].startswith("redis://" + REDIS_ALIAS + ":6379/")
                for key in BROKER_KEYS[1:]),
        "Unexpected production broker aliases",
    )
    require(set(services) == set(ROLES), "Incomplete background service inventory")
    publisher_profile(api_env, services, require_production=private_network is not None)
    if private_network is not None:
        require(private_network not in (PROJECT + "_egress", PROJECT + "_backend", "coolify")
                and private_network in api["NetworkSettings"]["Networks"],
                "Invalid runtime ingress network")
        bridge = networks[private_network]
        require(bridge["Name"] == private_network and bridge["Driver"] == "bridge"
                and bridge["Internal"] is True and bridge["EnableIPv6"] is False,
                "Runtime candidate requires the isolated IPv4 ingress bridge")
        generation_environment(api_env, candidate["revision"], candidate["revision"])
    result = {
        role: service_profile(
            role, services[role], api_env, api_ca, networks, private_network=private_network,
            old_revision=old_revision, new_revision=candidate["revision"],
        )
        for role in ROLES
    }
    require(len({value["id"] for value in result.values()}) == len(ROLES),
            "Duplicate service identity")
    return {"candidate": candidate["revision"], "image": candidate["image"],
            "run_id": candidate["run_id"], "run_attempt": candidate["run_attempt"],
            "private_api_id": api["Id"], "services": result,
            "apply_authorized": False}


def running_service(role):
    ids = docker(
        "ps", "-q", "--no-trunc", "--filter", "label=com.docker.compose.project=" + PROJECT,
        "--filter", "label=com.docker.compose.service=" + role,
    ).decode().splitlines()
    require(len(ids) == 1 and ID.fullmatch(ids[0]), "Missing or duplicate running service")
    return inspect("container", ids[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("run_id", type=int)
    parser.add_argument("attempt", type=int)
    args = parser.parse_args()
    try:
        # Import only the independently installed trusted controller on the host.
        from production_deploy_host import ProductionHost
        from verify_production_candidate import GitHub, verified_candidate

        require(os.geteuid() == 0, "Use the trusted root-owned controller")
        github = GitHub(os.environ["HOOKSTRIDE_GITHUB_READ_TOKEN"])
        host = ProductionHost(github)
        with host.lock():
            host.reconcile(apply=False)
            active = host.active()
            require(host.public_healthy(active["slot"]), "Existing public API is not healthy")
            candidate = verified_candidate(github, args.run_id)
            require(candidate["revision"] == args.revision
                    and candidate["run_attempt"] == args.attempt, "Release receipt changed")
            slot = "hookstride-prod-private-candidate-" + args.revision[:7]
            require(host.compatible(active, candidate, slot), "API schema parity failed")
            api = inspect("container", slot)
            image = inspect("image", candidate["image"])
            services = {role: running_service(role) for role in ROLES}
            names = {name for service in services.values()
                     for name in service["NetworkSettings"]["Networks"]}
            networks = {name: inspect("network", name) for name in names}
            plan = build_plan(candidate, api, image, services, networks)
            # Probe the actual worker network namespace without changing it.
            probe = (
                "from pathlib import Path; "
                "from deploy.egress.start_worker import routed_interfaces; "
                "raise SystemExit(bool(routed_interfaces(Path('/proc/net/route').read_text(), "
                "Path('/proc/net/ipv6_route').read_text())))"
            )
            docker("exec", services["worker"]["Id"], "python", "-B", "-c", probe)
            # Read-only check of the gateway code and client library against the new image.
            signature = (
                "import hashlib,psycopg; from pathlib import Path; "
                "path = Path('deploy/egress/database_gateway.py'); "
                "print(hashlib.sha256(path.read_bytes()).hexdigest(),"
                "psycopg.__version__,psycopg.pq.version())"
            )
            plan["gateway_implementation_matches"] = (
                docker("exec", services["database-gateway"]["Id"], "python", "-B", "-c", signature)
                == docker("exec", api["Id"], "python", "-B", "-c", signature)
            )
            require(verified_candidate(github, args.run_id) == candidate
                    and host.active() == active and host.public_healthy(active["slot"]),
                    "Release or route changed during inspection")
            require(all(running_service(role)["Id"] == services[role]["Id"] for role in ROLES),
                    "Service inventory changed during inspection")
            print(json.dumps(plan, sort_keys=True))
    except (ImportError, OSError, subprocess.SubprocessError, ValueError, TypeError,
            KeyError, AttributeError):
        print("Full-stack preflight refused; no deployment attempted.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
