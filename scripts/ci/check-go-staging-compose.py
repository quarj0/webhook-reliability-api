"""Validate the rendered Go staging network and service isolation."""

import argparse
import json
import sys
from pathlib import Path

import yaml

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--dashboard-network", default="hookstride-staging-go-history")
parser.add_argument("--django", action="store_true")
args = parser.parse_args()

# Coolify's proxy can stay attached to this bridge between deployments.
source = Path(__file__).resolve().parents[2] / "docker-compose.go-staging.yml"
assert yaml.safe_load(source.read_text())["networks"]["api-access"] == {}, (
    "Keep the base API bridge under its existing Compose project."
)

compose = json.load(sys.stdin)
networks = compose["networks"]
services = compose["services"]

assert networks["dashboard"]["name"] == args.dashboard_network
dashboard_members = {
    name for name, service in services.items() if "dashboard" in service.get("networks", {})
}
assert networks["erasure-db"]["name"] == "hookstride-staging-erasure-db"
assert networks["erasure-db"]["external"]
erasure_members = {
    name for name, service in services.items() if "erasure-db" in service.get("networks", {})
}
if args.django:
    assert erasure_members == {"worker"}
    assert set(services["worker"]["networks"]) == {"default", "egress", "erasure-db"}
    assert networks["dashboard"]["internal"]
    assert not networks["dashboard"].get("external", False)
    assert dashboard_members == {"api"}
    assert set(services["api"]["networks"]) == {"default", "dashboard"}
    api_env = services["api"]["environment"]
    assert api_env["HOOKSTRIDE_GO_STUDIO_PRIVATE_ORIGIN"] == "http://hookstride-go-dashboard:8092"
    assert "HOOKSTRIDE_GO_STUDIO_VERIFICATION_KEYS" not in api_env
    for name, service in services.items():
        if name != "api":
            assert not any(
                key.startswith("HOOKSTRIDE_GO_STUDIO_")
                for key in service.get("environment", {})
            ), name
    sys.exit(0)

worker = services["go-worker"]
proxy = services["egress-proxy"]
api = services["go-api"]
probe = services["go-destination-probe"]
sync = services["config-sync"]
postgres = services["postgres"]

assert services["init-schema"].get("restart") == "no", (
    "Coolify must leave init-schema stopped after a successful exit."
)
assert set(worker["networks"]) == {"worker-db", "delivery-egress"}
assert networks["worker-db"]["internal"] and networks["delivery-egress"]["internal"]
assert networks["control-db"]["internal"]
assert set(postgres["networks"]) == {"control-db", "worker-db", "erasure-db"}
assert erasure_members == {"postgres"}
assert postgres["networks"]["erasure-db"]["aliases"] == ["hookstride-go-erasure-postgres"]
assert set(proxy["networks"]) == {"proxy-uplink", "delivery-egress"}
assert set(sync["networks"]) == {"control-db", "source-uplink"}
assert sync["build"]["dockerfile"] == "deploy/go-staging/Dockerfile.sync"
# Feature availability is enforced by application entitlements, not deployment flags.
retired_flags = {
    "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID",
    "HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS",
    "HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID",
    "HOOKSTRIDE_GO_INBOUND_CONFIG_FILE",
    "WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED",
    "HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED",
    "HOOKSTRIDE_GO_PAYLOAD_CONTRACTS_ENABLED",
}
for service in services.values():
    assert not retired_flags.intersection(service.get("environment", {}))
assert networks["dashboard"]["external"]
assert dashboard_members == {"go-api", "go-destination-probe"}
assert set(probe["networks"]) == {"dashboard", "delivery-egress"}
assert probe["networks"]["dashboard"]["aliases"] == ["hookstride-go-destination-probe"]
assert "HOOKSTRIDE_DATA_PLANE_DATABASE_URL" not in probe["environment"]
assert probe["environment"]["HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY"] == (
    "http://hookstride-go-delivery-egress:3128"
)
assert api["networks"]["dashboard"]["aliases"] == ["hookstride-go-dashboard"]
assert set(api["networks"]) == {"control-db", "api-access", "dashboard"}
assert api["networks"]["api-access"]["aliases"] == ["hookstride-go-dashboard"]
assert {
    name for name, service in services.items() if "api-access" in service.get("networks", {})
} == {"go-api"}
assert networks["api-access"]["name"] == f'{compose["name"]}_api-access'
assert not networks["api-access"].get("external", False)
labels = api["labels"]
router = "traefik.http.routers.hookstride-go-staging-ingress"
assert labels[f"{router}.entrypoints"] == "https"
assert labels[f"{router}.tls"] == "true"
assert labels[f"{router}.rule"] == (
    "Host(`api-dev.hookstride.com`) && Method(`POST`) && "
    "PathRegexp(`^/go/ingest/v1/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/\z`)"
)
assert labels[
    "traefik.http.services.hookstride-go-staging-ingress.loadbalancer.server.port"
] == "8088"
assert "HOOKSTRIDE_GO_STAGING_SOURCE_INGRESS_KEY" not in api["environment"]
assert not any(":+" in str(value) for value in yaml.safe_load(source.read_text())
               ["services"]["go-api"]["environment"].values())
assert api["command"] == [
    "staging-serve-public-ingress"
    if sync["environment"]["WEBHOOK_INGRESS_ENCRYPTION_KEY"]
    else "staging-serve"
]
assert worker["command"] == ["staging-deliver-project"]
public_api_router = "traefik.http.routers.hookstride-go-staging-api"
assert labels[f"{public_api_router}.tls"] == "true"
assert labels[f"{public_api_router}.service"] == labels[f"{router}.service"]
public_api_rule = labels[f"{public_api_router}.rule"]
assert public_api_rule.startswith("Host(`api-dev.hookstride.com`) &&")
assert "Method(`GET`)" in public_api_rule and "Method(`POST`)" in public_api_rule
assert "/go/health/" in public_api_rule and "/go/api/v1/events/" in public_api_rule
assert "PathPrefix" not in public_api_rule and "export" not in public_api_rule
assert api["environment"]["HOOKSTRIDE_GO_PUBLIC_API_ENABLED"] == "1"
assert api["environment"]["HOOKSTRIDE_GO_STUDIO_LISTEN_ADDR"] == "0.0.0.0:8092"
assert "HOOKSTRIDE_GO_STUDIO_SIGNING_SEED" not in api["environment"]
assert all("8092" not in value and "/internal/v2/dashboard/studio" not in value
           for value in labels.values())
for name, service in services.items():
    if name != "go-api":
        assert not any(
            key.startswith("HOOKSTRIDE_GO_STUDIO_") for key in service.get("environment", {})
        ), name
assert networks["delivery-egress"]["ipam"]["config"][0]["subnet"] == "10.240.245.0/29"
assert {
    name for name, service in services.items() if "delivery-egress" in service.get("networks", {})
} == {"go-worker", "egress-proxy", "go-destination-probe"}
assert all(
    "ipv4_address" not in (service["networks"]["delivery-egress"] or {})
    for service in (worker, proxy)
)
assert proxy["networks"]["delivery-egress"]["aliases"] == ["hookstride-go-delivery-egress"]
assert not (proxy["networks"]["proxy-uplink"] or {}).get("aliases")
assert worker["environment"]["HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY"] == (
    "http://hookstride-go-delivery-egress:3128"
)
assert worker["environment"]["HOOKSTRIDE_GO_REQUIRE_ISOLATED_WORKER"] == "1"
assert "DATABASE_URL" not in worker["environment"]
assert "PGPASSWORD" not in sync["environment"]
assert proxy["build"]["dockerfile"] == "deploy/egress/Dockerfile.go-staging"
assert not proxy.get("volumes")
assert {name for name, service in services.items() if service.get("ports")} == {"go-api"}
[port] = api["ports"]
assert port["host_ip"] == "127.0.0.1" and port["target"] == 8088
