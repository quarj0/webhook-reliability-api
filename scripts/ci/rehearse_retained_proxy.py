"""Disposable real Docker proof of retained Squid config-layer equivalence."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import suppress

sys.path.insert(0, str(pathlib.Path("scripts/ops").resolve()))
from production_full_stack_go import (  # noqa: E402
    PROXY_CONFIG_SHA,
    _retained_proxy_layer_proof,
    default_snakeoil_drift,
    image_runtime,
    prove_proxy_snakeoil,
)

DOCKER = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]


def docker(args, timeout=120):
    return subprocess.check_output(DOCKER + args, timeout=timeout,
                                   stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def image(name):
    return json.loads(docker(["image", "inspect", name]))[0]


def build(directory, dockerfile, source, tag, epoch):
    config = directory / "deploy/egress/squid.conf"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_bytes(source)
    os.utime(config, (epoch, epoch))
    # Real Docker layers differ in timestamp only. Keep exact production
    # COPY and sed logic, then explicitly set a distinct final file mtime.
    path = directory / "Dockerfile"
    path.write_text(dockerfile.rstrip() + f" && touch -d @{epoch} /etc/squid/squid.conf\n")
    docker(["build", "--no-cache", "--pull=false", "-t", tag, str(directory)], 180)
    return image(tag)


def compare(left, right):
    old, new = tuple(left["RootFS"]["Layers"]), tuple(right["RootFS"]["Layers"])
    return _retained_proxy_layer_proof(left["Id"], right["Id"], old, new,
                                      left["Size"] + right["Size"])


def main():
    identity = uuid.uuid4().hex[:10]
    tags = [f"hookstride-retained-proxy-fixture:{identity}-{n}" for n in ("a", "b", "bad")]
    network = "hookstride-retained-proxy-fixture-" + identity
    container = "hookstride-retained-proxy-fixture-" + identity
    dockerfile = pathlib.Path("deploy/egress/Dockerfile.go-production").read_text()
    source = pathlib.Path("deploy/egress/squid.conf").read_bytes()
    try:
        # Resolve the base once on this isolated GitHub-hosted runner; all
        # subsequent builds use the same local base layers.
        docker(["pull", "ubuntu/squid:6.6-24.04_beta"], 180)
        with tempfile.TemporaryDirectory(prefix="hookstride-proxy-fixture-") as tmp:
            path = pathlib.Path(tmp)
            a = build(path, dockerfile, source, tags[0], 1700000000)
            b = build(path, dockerfile, source, tags[1], 1700000020)
            assert image_runtime(a) != image_runtime(b)
            assert compare(a, b) == PROXY_CONFIG_SHA
            print("PASS actual Docker timestamp-only layers preserve exact CONNECT config")
            bad = build(path, dockerfile, source + b"\n# changed fixture\n", tags[2], 1700000040)
            try:
                compare(a, bad)
            except ValueError:
                print("PASS actual Docker changed config rejected")
            else:
                raise AssertionError("different proxy config accepted")
        docker(["network", "create", "--internal", network])
        cid = docker(["run", "-d", "--name", container, "--network", network,
                      tags[0]]).decode().strip()
        for _ in range(30):
            try:
                docker(["exec", cid, "squid", "-k", "check"], 10)
                changes = docker(["diff", cid]).decode().splitlines()
                alias = default_snakeoil_drift(changes)
                if alias is not None:
                    prove_proxy_snakeoil(docker, cid, a, alias)
                    print("PASS real base entrypoint generated exact unused certificate artifacts")
                    break
            except subprocess.SubprocessError:
                pass
            time.sleep(1)
        else:
            raise AssertionError("real base generated certificate proof not obtained")
    finally:
        for args in (["rm", "-f", container], ["network", "rm", network],
                     ["image", "rm", "-f", *tags]):
            with suppress(subprocess.SubprocessError):
                docker(args)


if __name__ == "__main__":
    main()
