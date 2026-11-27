"""Validate the rendered Go staging network and service isolation."""

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--dashboard-network")
parser.add_argument("--shared-api-network")
args = parser.parse_args()

# Coolify checks the raw network name before Docker Compose resolves it.
source = Path(__file__).resolve().parents[2] / "docker-compose.go-staging.yml"
raw_network_name = yaml.safe_load(source.read_text())["networks"]["api-access"]["name"]
assert re.fullmatch(
    r"\$\{HOOKSTRIDE_GO_STAGING_API_NETWORK:-[A-Za-z0-9][A-Za-z0-9_.-]*\}", raw_network_name
), "Coolify requires a literal default for the Go API network name."

compose = json.load(sys.stdin)
networks = compose["networks"]
services = compose["services"]

worker = services["go-worker"]
proxy = services["egress-proxy"]
api = services["go-api"]
sync = services["config-sync"]
postgres = services["postgres"]

assert services["init-schema"].get("restart") == "no", (
    "Coolify must leave init-schema stopped after a successful exit."
)
assert set(worker["networks"]) == {"worker-db", "delivery-egress"}
assert networks["worker-db"]["internal"] and networks["delivery-egress"]["internal"]
assert networks["control-db"]["internal"]
assert set(postgres["networks"]) == {"control-db", "worker-db"}
assert set(proxy["networks"]) == {"proxy-uplink", "delivery-egress"}
assert set(sync["networks"]) == {"control-db", "source-uplink"}
assert sync["build"]["dockerfile"] == "deploy/go-staging/Dockerfile.sync"
api_networks = {"control-db", "api-access"}
if args.dashboard_network:
    api_networks.add("dashboard")
    assert networks["dashboard"]["external"]
    assert networks["dashboard"]["name"] == args.dashboard_network
    assert api["networks"]["dashboard"]["aliases"] == ["hookstride-go-dashboard"]
    assert {
        name for name, service in services.items() if "dashboard" in service.get("networks", {})
    } == {"go-api"}
else:
    assert "dashboard" not in networks
assert set(api["networks"]) == api_networks
assert api["networks"]["api-access"]["aliases"] == ["hookstride-go-dashboard"]
assert {
    name for name, service in services.items() if "api-access" in service.get("networks", {})
} == {"go-api"}
if args.shared_api_network:
    assert networks["api-access"]["external"]
    assert networks["api-access"]["name"] == args.shared_api_network
else:
    assert not networks["api-access"].get("external", False)
assert networks["delivery-egress"]["ipam"]["config"][0]["subnet"] == "10.240.245.0/29"
assert {
    name for name, service in services.items() if "delivery-egress" in service.get("networks", {})
} == {"go-worker", "egress-proxy"}
assert all(
    "ipv4_address" not in (service["networks"]["delivery-egress"] or {})
    for service in (worker, proxy)
)
assert worker["environment"]["HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY"] == "http://egress-proxy:3128"
assert "DATABASE_URL" not in worker["environment"]
assert "PGPASSWORD" not in sync["environment"]
assert proxy["build"]["dockerfile"] == "deploy/egress/Dockerfile.go-staging"
assert not proxy.get("volumes")
assert {name for name, service in services.items() if service.get("ports")} == {"go-api"}
[port] = api["ports"]
assert port["host_ip"] == "127.0.0.1" and port["target"] == 8088
