"""GitHub-hosted synthetic Docker proxy recreation proof, never an owner host."""
import json
import os
import secrets
import subprocess
import time

import production_proxy_attachment as attachment

IMAGE = "traefik:v3.8.1@sha256:e7db1d52872c35deece0a5094549bd49ff8f63f940b88b92b9fc6a48a80c729a"
PUBLIC = "hookstride-proxy-fixture-public"


def docker(*args):
    return subprocess.check_output(["docker", *args], timeout=120).decode().strip()


def obj(*args):
    value = json.loads(docker(*args))
    assert isinstance(value, list) and len(value) == 1
    return value[0]


def run_proxy(label):
    docker("run", "-d", "--name", attachment.PROXY_NAME,
           "--network", PUBLIC, "--label", "hookstride.ci.proxy-fixture=" + label,
           "--read-only", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges", IMAGE,
           "--entrypoints.web.address=:8080")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if inspect_proxy()["State"]["Running"]:
            return
        time.sleep(.05)
    raise RuntimeError("Synthetic pinned proxy failed to start")


def inspect_proxy():
    return obj("inspect", "--type", "container", attachment.PROXY_NAME)


def inspect_network():
    return obj("network", "inspect", attachment.PRIVATE_NAME)


def run():
    assert os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.getenv("GITHUB_ACTIONS") == "true"
    assert os.getenv("GITHUB_REPOSITORY") == "quarj0/webhook-reliability-api"
    # Never touch an existing fixture or real container/network.
    assert not docker("ps", "-aq", "--filter", "name=^/" + attachment.PROXY_NAME + "$")
    for name in (attachment.PRIVATE_NAME, PUBLIC):
        assert not docker("network", "ls", "-q", "--filter", "name=^" + name + "$")
    docker("pull", IMAGE)
    created = []
    label = secrets.token_hex(16)
    try:
        docker("network", "create", "--internal", attachment.PRIVATE_NAME)
        created.append(attachment.PRIVATE_NAME)
        docker("network", "create", PUBLIC)
        created.append(PUBLIC)
        # A failed run after Docker creates the container is still cleaned up
        # only under the exact synthetic name guarded above.
        run_proxy(label)
        network = inspect_network()
        proxy = inspect_proxy()
        pin = {"schema_version": 1, "proxy_name": attachment.PROXY_NAME,
               "network_name": network["Name"], "network_id": network["Id"],
               "proxy_image_id": proxy["Image"]}
        kwargs = {"inspect_proxy": inspect_proxy, "inspect_network": inspect_network,
                  "connect": lambda net, cid: docker("network", "connect", net, cid),
                  "forbidden": {"worker-db", "worker-egress"}}
        for generation in range(2):
            old_id = inspect_proxy()["Id"]
            try:
                attachment.ensure(pin, inspect_network(), **kwargs, apply=False)
            except ValueError:
                pass
            else:
                raise RuntimeError("Shadow repaired a missing attachment")
            assert attachment.PRIVATE_NAME not in inspect_proxy()["NetworkSettings"]["Networks"]
            assert attachment.ensure(pin, inspect_network(), **kwargs, apply=True)
            assert not attachment.ensure(pin, inspect_network(), **kwargs, apply=False)
            assert set(inspect_proxy()["NetworkSettings"]["Networks"]) == {
                PUBLIC, attachment.PRIVATE_NAME,
            }
            if generation == 0:
                docker("rm", "-f", old_id)
                run_proxy(label)
                assert inspect_proxy()["Id"] != old_id
        print("PASS exact actual pinned representative Traefik recreated; shadow read-only")
    finally:
        ids = docker("ps", "-aq", "--filter", "label=hookstride.ci.proxy-fixture=" + label)
        for identity in ids.splitlines():
            subprocess.run(["docker", "rm", "-f", identity], check=False, timeout=30)
        for name in reversed(created):
            subprocess.run(["docker", "network", "rm", name], check=False, timeout=30)


if __name__ == "__main__":
    run()
