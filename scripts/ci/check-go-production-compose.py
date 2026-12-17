"""Validate the rendered private Go production configuration without printing secrets."""

import json
import re
import sys
from urllib.parse import parse_qs, urlsplit


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    compose = json.load(sys.stdin)
    services = compose["services"]
    networks = compose["networks"]
    require(set(services) == {
        "database-gateway", "go-api", "go-worker", "go-destination-probe", "egress-proxy",
    }, "Unexpected production Go services")
    require("volumes" not in compose or not compose["volumes"], "Unexpected data volume")
    for service in services.values():
        require(not service.get("ports") and not service.get("network_mode"),
                "No host ports or network-mode bypass allowed")
        require(not service.get("privileged"), "Privileged service forbidden")
        require(not any(key.startswith("traefik.") for key in service.get("labels", {})),
                "Private candidate must not advertise public routes")
        require(not service.get("build"), "Production runtime must not build images on the host")
        require(re.fullmatch(r"[^\s@]+@sha256:[a-f0-9]{64}", service.get("image", "")),
                "Runtime image must be pinned by digest")
    require(services["go-api"]["command"] == ["serve-production-ingress"]
            and services["go-worker"]["command"] == ["deliver-production-fleet"]
            and services["go-worker"]["healthcheck"]["test"] ==
            ["CMD", "/hookstride-data-plane", "check-fleet-worker"],
            "Production Go processes must verify the pinned identity and worker readiness")
    go_images = {
        services[name]["image"] for name in ("go-api", "go-worker", "go-destination-probe")
    }
    require(len(go_images) == 1, "All Go services must use the same verified candidate image")
    require(set(services["database-gateway"]["networks"]) == {"production-db", "go-db"},
            "Database gateway must only bridge the production and private database networks")
    require(set(services["egress-proxy"]["networks"]) == {"proxy-uplink", "go-egress"},
            "Filtering proxy must not join database or dashboard networks")
    for network in ("go-db", "go-egress"):
        require(networks[network].get("internal") is True, "Go data networks must be internal")
    require(networks["go-private"].get("external") is True,
            "Private bridge must be provisioned and inspected independently")
    require(set(services["go-worker"]["networks"]) == {"go-db", "go-egress"},
            "Worker must have no direct uplink")
    require(set(services["go-api"]["networks"]) == {"go-db", "go-private"},
            "Go API must be private")
    require(set(services["go-destination-probe"]["networks"]) == {"go-private", "go-egress"},
            "Probe must have no database or direct uplink")
    gateway = services["database-gateway"]["environment"]
    baseline = urlsplit(gateway["DATABASE_URL"])
    require(baseline.hostname and baseline.path not in ("", "/"), "Missing database identity")
    require(baseline.username and baseline.password, "Missing control database login")
    expected_roles = {
        "go-api": "hookstride_prod_go_api",
        "go-worker": "hookstride_prod_go_worker",
    }
    for name in ("go-api", "go-worker"):
        service = services[name]
        env = service["environment"]
        dsn = urlsplit(env["HOOKSTRIDE_DATA_PLANE_DATABASE_URL"])
        require(dsn.scheme in ("postgres", "postgresql") and dsn.hostname == baseline.hostname
                and dsn.path == baseline.path and (dsn.port or 5432) == 5432
                and (baseline.port or 5432) == 5432, "Go must use the same PostgreSQL database")
        query = parse_qs(dsn.query)
        require(query.get("sslmode") == ["verify-full"]
                and query.get("sslrootcert") == ["/run/hookstride-db/ca.crt"],
                "Go connections require verified PostgreSQL TLS")
        require(set(query) <= {"sslmode", "sslrootcert", "connect_timeout"},
                "Unexpected DSN options could bypass the private database gateway")
        require(dsn.username and dsn.password, "Missing scoped database login")
        require(dsn.username == expected_roles[name] and dsn.username != baseline.username,
                "Go must use its dedicated production role, distinct from the control login")
        aliases = service.get("extra_hosts", {})
        if isinstance(aliases, list):
            require(f"{baseline.hostname}=10.240.246.4" in aliases
                    or f"{baseline.hostname}:10.240.246.4" in aliases,
                    "Database hostname must resolve to the private gateway")
        else:
            require(aliases.get(baseline.hostname) in ("10.240.246.4", ["10.240.246.4"]),
                    "Database hostname must resolve to the private gateway")
    worker = services["go-worker"]["environment"]
    api = services["go-api"]["environment"]
    probe = services["go-destination-probe"]["environment"]
    require(worker.get("HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY") ==
            probe.get("HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY") ==
            "http://hookstride-production-go-egress:3128",
            "Worker and probe must use the private filtering proxy")
    require(worker["HOOKSTRIDE_GO_FLEET_TARGET_ID"] == api["HOOKSTRIDE_GO_FLEET_TARGET_ID"],
            "Go fleet identity must agree")
    require(worker["HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY"] == "1"
            and worker["HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER"] == "1"
            and worker["HOOKSTRIDE_GO_DELIVERY_AUTHORITY_EPOCH"] == "1",
            "Worker authority and network fence required")
    print("PASS: private Go production topology; live network and database checks remain required")


if __name__ == "__main__":
    main()

