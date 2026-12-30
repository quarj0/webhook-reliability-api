"""Exact owner-pinned Coolify proxy attachment to the private Go ingress.

No network creation/removal, no Docker socket exposure, no DB/worker bridge.
Only the normal --apply path under its writer lock may repair a missing link.
"""
import json
import os
import re
import stat

PROXY_NAME = "coolify-proxy"
PRIVATE_NAME = "hookstride-production-go-private"
ID = re.compile(r"[a-f0-9]{64}")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate proxy bridge pin field")
        result[key] = value
    return result


def read_pin(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077,
                "Untrusted proxy bridge pin")
        raw = handle.read(2049)
    require(0 < len(raw) <= 2048, "Invalid proxy bridge pin size")
    value = json.loads(raw, object_pairs_hook=_unique)
    require(type(value) is dict and set(value) == {
        "schema_version", "proxy_name", "proxy_image_id", "network_name", "network_id",
    }, "Invalid proxy bridge pin fields")
    require(type(value["schema_version"]) is int and value["schema_version"] == 1
            and value["proxy_name"] == PROXY_NAME and value["network_name"] == PRIVATE_NAME
            and type(value["proxy_image_id"]) is str and IMAGE.fullmatch(value["proxy_image_id"])
            and type(value["network_id"]) is str and ID.fullmatch(value["network_id"]),
            "Unreviewed proxy or ingress bridge identity")
    return value


def _observe(pin, network, proxy, forbidden):
    require(network["Name"] == pin["network_name"] and network["Id"] == pin["network_id"]
            and network["Driver"] == "bridge" and network["Internal"] is True
            and network["EnableIPv6"] is False and network["Name"] not in forbidden,
            "Exact isolated private ingress bridge changed")
    require(proxy["Name"] == "/" + pin["proxy_name"] and ID.fullmatch(proxy["Id"])
            and proxy["Image"] == pin["proxy_image_id"] and proxy["State"]["Running"] is True,
            "Pinned Coolify proxy identity/image changed")
    attached = proxy["NetworkSettings"]["Networks"]
    require(type(attached) is dict and not (set(attached) & forbidden),
            "Proxy is attached to a restricted DB or worker bridge")
    if network["Name"] in attached:
        endpoint = attached[network["Name"]]
        require(endpoint["NetworkID"] == network["Id"] and endpoint.get("IPAddress")
                and not endpoint.get("IPAMConfig") and not endpoint.get("Links"),
                "Proxy private bridge attachment is not a dynamic exact endpoint")
    return attached


def ensure(pin, network, *, inspect_proxy, inspect_network, connect, forbidden, apply):
    proxy = inspect_proxy()
    before = _observe(pin, network, proxy, forbidden)
    if network["Name"] in before:
        return False
    require(apply, "Private proxy attachment missing; shadow cannot change networks")
    # Recheck exact image/container/network before a narrow connect. No
    # replacement or upgrade of the proxy is approved by this host capability.
    fresh_proxy, fresh_network = inspect_proxy(), inspect_network()
    require(fresh_proxy["Id"] == proxy["Id"]
            and _observe(pin, fresh_network, fresh_proxy, forbidden) == before,
            "Proxy or private bridge changed before repair")
    connect(network["Id"], proxy["Id"])
    after_proxy, after_network = inspect_proxy(), inspect_network()
    require(after_proxy["Id"] == proxy["Id"] and after_network["Id"] == network["Id"],
            "Proxy or bridge changed during repair")
    after = _observe(pin, after_network, after_proxy, forbidden)
    require(set(after) == set(before) | {network["Name"]}
            and all(after[name] == endpoint for name, endpoint in before.items()),
            "Unexpected proxy network change during exact reattachment")
    return True
