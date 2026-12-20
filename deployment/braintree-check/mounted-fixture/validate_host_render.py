"""Validate a private host-only Compose render without printing its environment."""

import ipaddress
import json
import re
import sys
from pathlib import Path

EXPECTED = {
    "postgres", "django-fixture", "init-schema", "go-api",
    "braintree-sandbox-verifier", "config-sync",
}
RFC1918 = tuple(ipaddress.ip_network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
IMAGE_KEYS = {
    "postgres": "postgres", "django-fixture": "postgres", "init-schema": "go",
    "go-api": "go", "braintree-sandbox-verifier": "sdk", "config-sync": "sync",
}


VERIFIER_MOUNT = "/run/hookstride-braintree-verifier"
RELAY_MOUNT = "/run/hookstride-braintree-relay"
VERIFIER_TOKEN = "braintree_verifier_token"
RELAY_TOKEN = "braintree_relay_token"
SDK_FILES = {
    "braintree_sandbox_merchant_id",
    "braintree_sandbox_public_key",
    "braintree_sandbox_private_key",
}
MOUNTS = {
    "postgres": {("/var/lib/postgresql/data", "volume", False)},
    "django-fixture": {("/var/lib/postgresql/data", "volume", False)},
    "init-schema": set(),
    "go-api": {(VERIFIER_MOUNT, "bind", True), (RELAY_MOUNT, "bind", False)},
    "braintree-sandbox-verifier": {(VERIFIER_MOUNT, "bind", False)},
    "config-sync": {
        ("/app/fixture.py", "bind", True), ("/fixture-sql", "bind", True),
        ("/app/fixture-ca.crt", "bind", True),
    },
}
SECRETS = {
    "go-api": {VERIFIER_TOKEN, RELAY_TOKEN},
    "braintree-sandbox-verifier": {VERIFIER_TOKEN, *SDK_FILES},
}


def check(model, project, subnet, images):
    services = model["services"]
    assert model["name"] == project and set(services) == EXPECTED
    network = ipaddress.ip_network(subnet, strict=True)
    assert network.version == 4 and network.prefixlen == 29 and any(
        network.subnet_of(candidate) for candidate in RFC1918
    )
    assert set(model["networks"]) == {"control-db"}
    control = model["networks"]["control-db"]
    assert control["name"] == project + "_control-db"
    assert control.get("internal") is True and not control.get("external")
    assert control["ipam"]["config"] == [{"subnet": subnet}]
    assert set(model["secrets"]) == {VERIFIER_TOKEN, RELAY_TOKEN, *SDK_FILES}
    assert all(Path(spec["file"]).is_absolute() for spec in model["secrets"].values())
    assert set(model["volumes"]) == {"go-fixture-data", "django-fixture-data"}
    assert all(
        item["name"] == f"{project}_{name}" and not item.get("external")
        for name, item in model["volumes"].items()
    )
    for name, service in services.items():
        image_role = IMAGE_KEYS[name]
        assert service["image"] == images[image_role]
        assert re.fullmatch(rf"hs-bt-fixture-[0-9]+-[0-9]+-{image_role}:local", service["image"])
        mounts = service.get("volumes", [])
        for mount in mounts:
            if mount["type"] == "bind":
                assert Path(mount["source"]).is_absolute()
                assert mount["bind"]["create_host_path"] is False
        assert len(mounts) == len(MOUNTS[name])
        assert {
            (m["target"], m["type"], m.get("read_only", False)) for m in mounts
        } == MOUNTS[name]
        secrets = service.get("secrets", [])
        assert {item if isinstance(item, str) else item["source"] for item in secrets} == (
            SECRETS.get(name, set())
        )
        assert not any(service.get(k) for k in (
            "build", "ports", "expose", "privileged", "devices", "container_name", "pid", "ipc",
        ))
        assert service["pull_policy"] == "never" and service["restart"] == "no"
        assert service["labels"] == {
            "org.hookstride.fixture": "braintree-mounted-private",
            "traefik.enable": "false",
        }
        assert service["pids_limit"] == 64 and int(service["mem_limit"]) == 256 * 1024 * 1024
        assert float(service["cpus"]) == 0.5
        assert service["security_opt"] == ["no-new-privileges:true"]
        if name == "braintree-sandbox-verifier":
            assert service["network_mode"] == "none" and not service.get("networks")
        else:
            assert set(service["networks"]) == {"control-db"} and not service.get("network_mode")
        if IMAGE_KEYS[name] != "postgres":
            assert service["read_only"] and service["cap_drop"] == ["ALL"]
    assert services["go-api"]["command"] == ["staging-serve-public-ingress"]
    assert services["init-schema"]["command"] == ["init-schema"]
    assert services["config-sync"]["command"] == ["python", "/app/fixture.py", "before"]


if __name__ == "__main__":
    project, subnet, postgres_image, go_image, sdk_image, sync_image = sys.argv[1:]
    check(json.load(sys.stdin), project, subnet, {
        "postgres": postgres_image,
        "go": go_image,
        "sdk": sdk_image,
        "sync": sync_image,
    })
    print("Host manifest render qualified; no resources were started or reserved.")
