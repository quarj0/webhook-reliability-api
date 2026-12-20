"""Render with dummy settings; never start Docker or read local deployment secrets."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "disposable-braintree-compose-fixture"
PLACEHOLDER_ID = "11111111-1111-4111-8111-111111111111"
SUBNET = "10.240.245.0/29"


def fixture_environment():
    # Keep only process plumbing; in particular do not inherit Compose options,
    # runtime credentials or any Braintree project configuration from the host.
    env = {key: os.environ[key] for key in ("HOME", "PATH") if key in os.environ}
    env.update({
        "HOOKSTRIDE_GO_STAGING_POSTGRES_PASSWORD": "render-only",
        "HOOKSTRIDE_GO_STAGING_DJANGO_SECRET_KEY": "render-only",
        "HOOKSTRIDE_GO_STAGING_SOURCE_DATABASE_URL": "postgresql://fixture@invalid.example/never_use",
        "HOOKSTRIDE_GO_STAGING_SOURCE_SIGNING_KEYS": '{"k1":"render-only"}',
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY": "render-only",
        "HOOKSTRIDE_GO_FLEET_TARGET_ID": PLACEHOLDER_ID,
    })
    for name in (
        "TARGET_ID", "WORKSPACE_ID", "PROJECT_ID", "SOURCE_ID", "ACTIVATION_ID", "DESTINATION_ID",
    ):
        env[f"HOOKSTRIDE_BRAINTREE_{name}"] = PLACEHOLDER_ID
    for name in (
        "VERIFIER_SOCKET_DIR", "RELAY_SOCKET_DIR", "PRIVATE_TOKEN_FILE", "RELAY_TOKEN_FILE",
    ):
        env[f"HOOKSTRIDE_BRAINTREE_{name}"] = f"/nonexistent/render-only/{name.lower()}"
    for name in ("MERCHANT_ID", "PUBLIC_KEY", "PRIVATE_KEY"):
        env[f"BRAINTREE_SANDBOX_{name}_FILE"] = f"/nonexistent/render-only/{name.lower()}"
    return env


def isolated(model):
    services = model["services"]
    networks = model["networks"]
    volumes = model["volumes"]
    return (
        all(
            not resource.get("external") and resource.get("name", "").startswith(PROJECT + "_")
            for resource in (*networks.values(), *volumes.values())
        )
        and all(
            not service.get("ports")
            and not any(
                key.startswith(("traefik.", "caddy.", "coolify."))
                for key in service.get("labels", {})
            )
            for service in services.values()
        )
        and networks["erasure-db"]["internal"]
        and networks["dashboard"]["internal"]
        and networks["delivery-egress"]["ipam"]["config"][0]["subnet"] == SUBNET
        and volumes["go_staging_data"]["name"] == PROJECT + "_go_staging_data"
        and services["braintree-sandbox-verifier"]["network_mode"] == "none"
        and set(services["go-api"]["networks"]) == {"control-db"}
    )


def render(compose_command, guard):
    files = (
        "docker-compose.go-staging.yml",
        "docker-compose.go-staging.braintree-sandbox.yml",
    )
    if guard:
        files += ("deployment/braintree-check/go-isolation-guard.compose.yml",)
    command = [*compose_command, "--env-file", os.devnull, "-p", PROJECT]
    for file in files:
        command.extend(("-f", file))
    return json.loads(subprocess.check_output(
        [*command, "config", "--format", "json"], cwd=ROOT, env=fixture_environment(),
    ))


def main():
    # A standalone official Compose binary is optional for local verification;
    # CI uses the existing docker compose plugin on disposable hosted runners.
    compose_command = sys.argv[1:] or ["docker", "compose"]
    baseline = render(compose_command, guard=False)
    assert not isolated(baseline), "guard test must detect inherited shared networks"
    assert all(baseline["networks"][name]["external"] for name in ("erasure-db", "dashboard"))
    guarded = render(compose_command, guard=True)
    assert isolated(guarded), "isolated Braintree Go Compose contract failed"
    print("Braintree isolation passed: no external networks, shared volumes, ports or edge labels")


if __name__ == "__main__":
    main()
